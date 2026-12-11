"""Report schedule runs (#281, ADR 0393 "Runs") end to end on the real database: a timer per
slot renders the report with the creator's current access, stores the file and queues one
member email per active member recipient; arming keeps one pending timer at `next_run_at`;
stale and duplicate timers send nothing; "Send now" and the run log; part-1 limits (outside
recipients, dashboards) and failures. All data is synthetic."""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.report_constants import ReportKey
from app.core.reports import CATALOGUE
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.report_schedule import ReportScheduleRun
from app.repositories.reliability import TimerRepository
from app.services.report_service import ReportService
from app.services.timer_dispatch_service import FireReport, TimerDispatchService
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.reports.support import book_data, ok
from tests.integration.reports.test_report_schedules_api import APPROVALS, URL, body, sql, user_id

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
SLOT = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
NEXT = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
DAILY = {"frequency": "daily", "time": "09:00", "timezone": "UTC"}
KIND = "report_schedule.run"
SAVED = "/api/v1/saved-views"
COST_TITLES = {
    CATALOGUE[ReportKey.ORDER_BOOK].column(k).title
    for k in ("supplier", "unit_cost", "balance_cost", "margin_pct")
}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture(autouse=True)
def timer_storage(monkeypatch: pytest.MonkeyPatch, storage: FakeStorage) -> None:
    """The timer handler takes the storage from the factory: the test's fake."""
    monkeypatch.setattr("app.clients.storage.factory.get_storage", lambda: storage)


def system(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def execute(ws: Workspace, statement: str, **params: Any) -> None:
    """A write as the system, in the workspace's RLS transaction."""
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(text(statement), params)


async def make(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    recipients: list[dict[str, Any]],
    **kw: Any,
) -> dict[str, Any]:
    data = body(recipients, cadence=DAILY, **{"skip_if_empty": False, **kw})
    return await ok(await client.post(URL, json=data, headers=headers), 201)


async def fire(ws: Workspace, at: datetime | None = None) -> FireReport:
    """Move the clock to `at` and run the workspace's due timers through the dispatcher."""
    if at is not None:
        clock.advance(at - clock.now())
    return await TimerDispatchService(ws.sessions).fire_due(system(ws), now=clock.now())


async def pending(ws: Workspace, sid: str) -> list[datetime]:
    got = await sql(
        ws,
        "SELECT due_at FROM timers WHERE kind = :k AND subject_id = :s AND status = 'pending'"
        " ORDER BY due_at",
        k=KIND,
        s=sid,
    )
    return [r[0] for r in got]


async def add_timer(ws: Workspace, sid: str, slot: datetime, due: datetime) -> None:
    """A second timer row for a slot (no dedupe key), as a redelivery or a stale timer."""
    async with tenant_session(system(ws), ws.sessions) as s:
        await TimerRepository(s).schedule(
            tenant_id=ws.tenant_id,
            kind=KIND,
            subject_type="report_schedule",
            subject_id=uuid.UUID(sid),
            due_at=due,
            payload={"schedule_id": sid, "scheduled_for": slot.isoformat()},
        )


async def runs(ws: Workspace, sid: str) -> list[dict[str, Any]]:
    got = await sql(
        ws,
        "SELECT id, status, trigger, scheduled_for, recipient_count, row_count, file_name, error"
        " FROM report_schedule_runs WHERE schedule_id = :s ORDER BY ran_at, id",
        s=sid,
    )
    keys = ("id", "status", "trigger", "scheduled_for", "recipient_count", "row_count")
    return [dict(zip((*keys, "file_name", "error"), r, strict=True)) for r in got]


async def emails(ws: Workspace) -> list[tuple[Any, ...]]:
    return list(
        await sql(
            ws,
            "SELECT subject_id, payload, idempotency_key FROM outbox WHERE subject_type ="
            " 'report_schedule_run' ORDER BY payload->>'to'",
        )
    )


async def schedule_row(ws: Workspace, sid: str) -> tuple[Any, ...]:
    [row] = await sql(
        ws,
        "SELECT status, next_run_at, last_run_at, last_run_status, version FROM"
        " report_schedules WHERE id = :s",
        s=sid,
    )
    return tuple(row)


async def events(ws: Workspace, sid: str) -> list[tuple[Any, ...]]:
    return list(
        await sql(
            ws,
            "SELECT type, payload FROM domain_events WHERE subject_id = :s ORDER BY occurred_at,"
            " id",
            s=sid,
        )
    )


def header(data: bytes) -> list[Any]:
    sheet = load_workbook(io.BytesIO(data)).worksheets[0]
    return list(next(sheet.iter_rows(values_only=True)))


async def email_of(ws: Workspace, uid: str) -> str:
    [(email,)] = await sql(ws, "SELECT email FROM users WHERE id = :u", u=uid)
    return str(email)


async def test_ac1_scheduled_run_sends(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    a, b = await ws.add_member(Role.SALES), await ws.add_member(Role.OPERATIONS)
    ua, ub = await user_id(ws, a), await user_id(ws, b)
    made = await make(client, owner, [{"user_id": ua}, {"user_id": ub}])
    sid = made["id"]
    assert datetime.fromisoformat(made["next_run_at"]) == SLOT
    assert await pending(ws, sid) == [SLOT]

    # Not due yet: nothing runs.
    await fire(ws)
    assert await runs(ws, sid) == []

    await fire(ws, SLOT)
    [run] = await runs(ws, sid)
    total = await ok(await client.get("/api/v1/reports/order-book", headers=owner))
    assert run["status"] == "sent"
    assert run["trigger"] == "schedule"
    assert run["scheduled_for"] == SLOT
    assert run["recipient_count"] == 2
    assert run["row_count"] == total["totals"]["count"] > 0
    assert run["file_name"] == "order-book-2026-12-02.xlsx"
    assert run["error"] is None
    status, next_run_at, last_run_at, last_status, version = await schedule_row(ws, sid)
    assert (status, next_run_at, last_run_at, last_status) == ("active", NEXT, SLOT, "sent")
    assert version == made["version"] == 1
    assert await pending(ws, sid) == [NEXT]

    key = f"report-schedules/{run['id']}.xlsx"
    data = await storage.get(system(ws), key)
    assert header(data)
    sent = await emails(ws)
    assert [p["to"] for _, p, _ in sent] == sorted([await email_of(ws, ua), await email_of(ws, ub)])
    for subject_id, payload, idem in sent:
        assert subject_id == run["id"]
        assert idem == f"report_schedule_run:{run['id']}:{payload['user_id']}"
        assert payload["subject"] == "Order book"
        assert "Order book" in payload["body_text"]
        assert "2026-12-02" in payload["body_text"]
        assert payload["attachments"] == [
            {
                "storage_key": key,
                "file_name": "order-book-2026-12-02.xlsx",
                "mime_type": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            }
        ]
    types = [t for t, _ in await events(ws, sid)]
    assert types == ["report_schedule.created", "report_schedule.run_sent"]
    [(_, run_event)] = [e for e in await events(ws, sid) if e[0] == "report_schedule.run_sent"]
    assert run_event == {
        "run_id": str(run["id"]),
        "trigger": "schedule",
        "status": "sent",
        "error": None,
        "recipient_count": 2,
    }
    audit = await sql(
        ws, "SELECT action, summary FROM audit_log WHERE subject_id = :s ORDER BY id", s=sid
    )
    assert ("update", "Sent report schedule Weekly order book to 2 recipient(s)") in audit

    # A member who left is skipped and not counted.
    await execute(ws, "UPDATE memberships SET status = 'disabled' WHERE user_id = :u", u=ub)
    await fire(ws, NEXT)
    second = (await runs(ws, sid))[-1]
    assert (second["status"], second["recipient_count"]) == ("sent", 1)
    assert len(await emails(ws)) == 3


async def test_ac2_arming_and_stale_timers(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    member = {"user_id": await user_id(ws, await ws.add_member(Role.SALES))}
    made = await make(client, owner, [member])
    sid, path = made["id"], f"{URL}/{made['id']}"
    assert await pending(ws, sid) == [SLOT]

    async def call(method: str, url: str, version: int, **kw: Any) -> dict[str, Any]:
        r = await client.request(method, url, headers={**owner, "If-Match": f'W/"{version}"'}, **kw)
        assert r.status_code in (200, 204), r.text
        return r.json() if r.status_code == 200 else {}

    # A new cadence moves the one timer.
    weekly = {**DAILY, "time": "18:00"}
    changed = await call("PATCH", path, 1, json={"cadence": weekly})
    moved = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    assert datetime.fromisoformat(changed["next_run_at"]) == moved
    assert await pending(ws, sid) == [moved]
    # Pause: none. Resume: one.
    await call("POST", f"{path}/pause", 2)
    assert await pending(ws, sid) == []
    resumed = await call("POST", f"{path}/resume", 3)
    assert await pending(ws, sid) == [datetime.fromisoformat(resumed["next_run_at"])]
    # Archive: none. Restore: one.
    await call("DELETE", path, 4)
    assert await pending(ws, sid) == []
    restored = await call("POST", f"{path}/restore", 5)
    assert await pending(ws, sid) == [datetime.fromisoformat(restored["next_run_at"])]

    # Approved: an outside recipient waits with no timer, then gets one.
    outside = await make(client, owner, [member, {"email": "rm@bank.example"}], name="Bank")
    assert outside["status"] == "pending_approval"
    assert await pending(ws, outside["id"]) == []
    await ok(
        await client.post(f"{APPROVALS}/{outside['approval_id']}/approve", json={}, headers=owner)
    )
    [(next_run_at,)] = await sql(
        ws, "SELECT next_run_at FROM report_schedules WHERE id = :s", s=outside["id"]
    )
    assert next_run_at is not None
    assert await pending(ws, outside["id"]) == [next_run_at]

    # Stale timers do nothing: an old slot, a paused schedule, an archived one.
    await add_timer(ws, sid, SLOT, NOW)  # SLOT is no longer next_run_at (18:00 now)
    await fire(ws)
    assert await runs(ws, sid) == []
    current = (await ok(await client.get(path, headers=owner)))["version"]
    await call("POST", f"{path}/pause", current)
    await add_timer(ws, sid, moved, NOW)
    await fire(ws)
    await call("POST", f"{path}/resume", current + 1)
    await call("DELETE", path, current + 2)
    await add_timer(ws, sid, moved, NOW)
    await fire(ws)
    assert await runs(ws, sid) == []
    assert await emails(ws) == []


async def test_ac3_skip_empty(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    member = {"user_id": await user_id(ws, await ws.add_member(Role.SALES))}
    made = await make(client, ws.headers(), [member], skip_if_empty=True)
    await fire(ws, SLOT)
    [run] = await runs(ws, made["id"])
    assert (run["status"], run["row_count"], run["file_name"], run["recipient_count"]) == (
        "skipped_empty",
        0,
        None,
        0,
    )
    assert not [k for k in storage.objects if "report-schedules/" in str(k)]
    assert await emails(ws) == []
    assert (await schedule_row(ws, made["id"]))[:4] == ("active", NEXT, SLOT, "skipped_empty")
    assert await pending(ws, made["id"]) == [NEXT]
    assert "report_schedule.run_skipped" in [t for t, _ in await events(ws, made["id"])]


async def test_ac4_creator_visibility_saved_view_and_lost_access(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    sales = await ws.add_member(Role.SALES)
    member = {"user_id": await user_id(ws, sales)}
    # A viewer's schedule: the file has none of the cost columns.
    viewer = await ws.add_member(Role.VIEWER)
    theirs = await make(client, viewer, [member], name="Viewer's book")
    # The owner's saved view: USD lines only, three columns (one a cost the owner sees).
    view = await ok(
        await client.post(
            SAVED,
            json={
                "page": "report:order-book",
                "name": "USD book",
                "filters": {"currency": "USD"},
                "columns": ["order_ref", "customer", "unit_cost"],
            },
            headers=owner,
        ),
        201,
    )
    viewed = await make(
        client,
        owner,
        [member],
        name="USD view",
        target={"kind": "report", "report_key": "order-book", "saved_view_id": view["id"]},
    )
    # A creator who is no longer an active member.
    ops = await ws.add_member(Role.OPERATIONS)
    gone = await make(client, ops, [member], name="Ops book")
    await execute(
        ws,
        "UPDATE memberships SET status = 'disabled' WHERE user_id = :u",
        u=await user_id(ws, ops),
    )

    await fire(ws, SLOT)
    [vrun] = await runs(ws, theirs["id"])
    assert vrun["status"] == "sent"
    columns = header(await storage.get(system(ws), f"report-schedules/{vrun['id']}.xlsx"))
    assert columns
    assert not COST_TITLES & set(columns)

    [srun] = await runs(ws, viewed["id"])
    usd = await ok(
        await client.get(
            "/api/v1/reports/order-book", params={"filters": '{"currency": "USD"}'}, headers=owner
        )
    )
    assert srun["status"] == "sent"
    assert srun["row_count"] == usd["totals"]["count"]
    book = CATALOGUE[ReportKey.ORDER_BOOK]
    titles = [book.column(k).title for k in ("order_ref", "customer", "unit_cost")]
    data = await storage.get(system(ws), f"report-schedules/{srun['id']}.xlsx")
    assert header(data)[:3] == titles
    assert len([c for c in header(data) if c is not None]) == 3

    [grun] = await runs(ws, gone["id"])
    assert (grun["status"], grun["error"], grun["file_name"]) == (
        "failed",
        "creator_no_access",
        None,
    )
    status, next_run_at, _, last_status, version = await schedule_row(ws, gone["id"])
    assert (status, next_run_at, last_status, version) == ("paused", None, "failed", 2)
    assert await pending(ws, gone["id"]) == []
    paused = [p for t, p in await events(ws, gone["id"]) if t == "report_schedule.paused"]
    assert paused
    assert paused[0]["reason"] == "creator_no_access"

    # The saved view is archived: failed, the schedule stays active.
    await execute(ws, "UPDATE saved_views SET archived_at = now() WHERE id = :v", v=view["id"])
    await fire(ws, NEXT)
    last = (await runs(ws, viewed["id"]))[-1]
    assert (last["status"], last["error"]) == ("failed", "saved_view_unavailable")
    assert (await schedule_row(ws, viewed["id"]))[0] == "active"


async def insert_slot_run(ws: Workspace, sid: str) -> None:
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            ReportScheduleRun(
                tenant_id=ws.tenant_id,
                schedule_id=uuid.UUID(sid),
                ran_at=clock.now(),
                status="sent",
                recipient_count=0,
                trigger="schedule",
                scheduled_for=SLOT,
            )
        )
        await s.flush()


async def test_ac5_duplicate_timer_sends_once(client: httpx.AsyncClient, ws: Workspace) -> None:
    await book_data(client, ws)
    a, b = await ws.add_member(Role.SALES), await ws.add_member(Role.FINANCE)
    made = await make(
        client, ws.headers(), [{"user_id": await user_id(ws, a)}, {"user_id": await user_id(ws, b)}]
    )
    sid = made["id"]
    # Two timer rows for one slot.
    await add_timer(ws, sid, SLOT, SLOT)
    await fire(ws, SLOT)
    assert len(await runs(ws, sid)) == 1
    assert len(await emails(ws)) == 2
    # A re-delivered timer for the slot that already ran.
    await add_timer(ws, sid, SLOT, SLOT + timedelta(minutes=1))
    await fire(ws, SLOT + timedelta(minutes=1))
    assert len(await runs(ws, sid)) == 1
    assert len(await emails(ws)) == 2
    # The database refuses a second scheduled run for the slot.
    with pytest.raises(IntegrityError, match="ux_report_schedule_runs_slot"):
        await insert_slot_run(ws, sid)


async def test_ac6_send_now_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    creator = await ws.add_member(Role.SALES)
    member = {"user_id": await user_id(ws, creator)}
    made = await make(client, creator, [member])
    path = f"{URL}/{made['id']}/send-now"

    r = await client.post(path, headers={**creator, "Idempotency-Key": "sn-1"})
    first = await ok(r, 202)
    assert (first["trigger"], first["status"], first["scheduled_for"]) == ("manual", "sent", None)
    assert first["recipient_count"] == 1
    assert first["file_name"] == "order-book-2026-12-01.xlsx"
    # Replay with the same key: the same run, nothing more.
    again = await ok(await client.post(path, headers={**creator, "Idempotency-Key": "sn-1"}), 202)
    assert again["id"] == first["id"]
    assert len(await runs(ws, made["id"])) == 1
    status, next_run_at, _last_run_at, last_status, version = await schedule_row(ws, made["id"])
    assert (status, next_run_at, last_status, version) == ("active", SLOT, "sent", 1)
    assert await pending(ws, made["id"]) == [SLOT]

    # Another member who is neither creator nor admin: 403.
    colleague = await ws.add_member(Role.SALES)
    denied = await client.post(path, headers=colleague)
    assert denied.status_code == 403
    assert denied.json()["details"]["code"] == "schedule_change_not_allowed"
    # Not in this workspace: 404.
    assert (await client.post(f"{URL}/{uuid.uuid4()}/send-now", headers=owner)).status_code == 404

    # Paused works (an admin may send anyone's).
    await ok(
        await client.post(f"{URL}/{made['id']}/pause", headers={**creator, "If-Match": 'W/"1"'})
    )
    for _ in range(4):
        clock.advance(timedelta(minutes=5))
        await ok(await client.post(path, headers=owner), 202)
    # The 6th within the hour: 429 with Retry-After until the oldest leaves the window.
    limited = await client.post(path, headers=owner)
    assert limited.status_code == 429, limited.text
    assert limited.json()["details"]["code"] == "send_now_limited"
    assert int(limited.headers["retry-after"]) == 60 * 60 - 20 * 60
    clock.advance(timedelta(minutes=41))
    await ok(await client.post(path, headers=owner), 202)
    assert (await schedule_row(ws, made["id"]))[1] is None  # paused: still no next run

    # Pending approval, rejected, archived: 409.
    outside = await make(client, owner, [member, {"email": "rm@bank.example"}], name="Bank")
    for sid, change in (
        (outside["id"], None),
        (made["id"], "UPDATE report_schedules SET status = 'rejected' WHERE id = :s"),
        (
            made["id"],
            "UPDATE report_schedules SET status = 'paused', archived_at = now() WHERE id = :s",
        ),
    ):
        if change:
            await execute(ws, change, s=sid)
        r = await client.post(f"{URL}/{sid}/send-now", headers=owner)
        assert r.status_code == 409, r.text
        assert r.json()["details"]["code"] == "schedule_not_sendable"


async def test_ac7_runs_list_isolation_and_permission(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    owner = ws.headers()
    member = {"user_id": await user_id(ws, await ws.add_member(Role.SALES))}
    made = await make(client, owner, [member])
    path = f"{URL}/{made['id']}"
    one = await ok(await client.post(f"{path}/send-now", headers=owner), 202)
    clock.advance(timedelta(minutes=1))
    two = await ok(await client.post(f"{path}/send-now", headers=owner), 202)

    page = await ok(await client.get(f"{path}/runs", params={"limit": 1}, headers=owner))
    assert [r["id"] for r in page["items"]] == [two["id"]]
    assert page["next_cursor"]
    rest = await ok(
        await client.get(
            f"{path}/runs", params={"limit": 1, "cursor": page["next_cursor"]}, headers=owner
        )
    )
    assert [r["id"] for r in rest["items"]] == [one["id"]]
    assert rest["next_cursor"] is None
    everything = await ok(
        await client.get(f"{path}/runs", headers=await ws.add_member(Role.VIEWER))
    )
    assert [r["id"] for r in everything["items"]] == [two["id"], one["id"]]
    assert set(everything["items"][0]) == {
        "id",
        "schedule_id",
        "ran_at",
        "scheduled_for",
        "status",
        "trigger",
        "recipient_count",
        "row_count",
        "file_name",
        "error",
    }

    # Another workspace's id is not found; its runs are not readable.
    theirs = other_ws.headers()
    assert (await client.get(f"{path}/runs", headers=theirs)).status_code == 404
    assert (await client.post(f"{path}/send-now", headers=theirs)).status_code == 404
    assert (await sql(other_ws, "SELECT count(*) FROM report_schedule_runs"))[0][0] == 0
    # A role without trade:read: 403.
    role = await create_role(
        client,
        ws,
        name=f"Tenant only {uuid.uuid4().hex[:6]}",
        permissions=["tenant:read"],
        hidden_fields=[],
    )
    nobody = await member_with_role(client, ws, role)
    assert (await client.get(f"{path}/runs", headers=nobody)).status_code == 403
    assert (await client.post(f"{path}/send-now", headers=nobody)).status_code == 403


async def test_ac8_part1_limits_and_failures(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = ws.headers()
    await book_data(client, ws)
    uid = await user_id(ws, await ws.add_member(Role.SALES))
    member = {"user_id": uid}

    async def approved(recipients: list[dict[str, Any]], name: str) -> str:
        made = await make(client, owner, recipients, name=name)
        await ok(
            await client.post(f"{APPROVALS}/{made['approval_id']}/approve", json={}, headers=owner)
        )
        return str(made["id"])

    mixed = await approved([member, {"email": "rm@bank.example"}], "Mixed")
    outside_only = await approved([{"email": "cfo@buyer.example"}], "Outside only")
    dashboard = (await make(client, owner, [member], name="Dashboard"))["id"]
    await execute(
        ws,
        "UPDATE report_schedules SET target = CAST(:t AS jsonb) WHERE id = :s",
        t=f'{{"kind": "dashboard", "dashboard_id": "{uuid.uuid4()}"}}',
        s=dashboard,
    )

    await fire(ws, SLOT)
    [m] = await runs(ws, mixed)
    assert (m["status"], m["recipient_count"], m["error"]) == ("sent", 1, "external_not_sent")
    [o] = await runs(ws, outside_only)
    assert (o["status"], o["recipient_count"], o["error"]) == ("failed", 0, "external_not_sent")
    sent = await emails(ws)
    assert [p["to"] for _, p, _ in sent] == [await email_of(ws, uid)]
    outbox_text = str(
        await sql(ws, "SELECT payload FROM outbox WHERE subject_type = 'report_schedule_run'")
    )
    assert "rm@bank.example" not in outbox_text
    assert "cfo@buyer.example" not in outbox_text
    [d] = await runs(ws, dashboard)
    assert (d["status"], d["error"]) == ("failed", "target_not_supported")
    assert (await schedule_row(ws, dashboard))[0] == "active"

    # An unexpected error: retried on the first attempt, a failed run on the second.
    broken = (await make(client, owner, [member], name="Broken"))["id"]

    async def boom(self: ReportService, prep: Any) -> Any:
        raise RuntimeError("synthetic render failure")

    monkeypatch.setattr(ReportService, "all_totals", boom)
    await fire(ws, NEXT)
    assert await runs(ws, broken) == []
    [(attempts, due_at)] = await sql(
        ws,
        "SELECT attempts, due_at FROM timers WHERE kind = :k AND subject_id = :s AND status ="
        " 'pending'",
        k=KIND,
        s=broken,
    )
    assert attempts == 1
    assert due_at > NEXT
    assert (await schedule_row(ws, broken))[1] == NEXT
    await fire(ws, due_at)
    [failed] = await runs(ws, broken)
    assert (failed["status"], failed["error"], failed["scheduled_for"]) == (
        "failed",
        "render_failed",
        NEXT,
    )
    following = NEXT + timedelta(days=1)
    assert (await schedule_row(ws, broken))[1] == following
    assert await pending(ws, broken) == [following]
