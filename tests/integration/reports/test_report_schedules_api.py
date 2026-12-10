"""Report schedules (#264, ADR 0393) end to end: member-only schedules run at once, an outside
address waits for a never-automatic `approve_report_schedule` decision that stands until what was
approved changes, target and recipient rules, pause/resume/archive/restore with If-Match, tenant
isolation and who may change a schedule. All data is synthetic."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import copy
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.reports.support import API, ok

pytestmark = pytest.mark.asyncio

URL = f"{API}/report-schedules"
APPROVALS = f"{API}/approvals"
Headers = dict[str, str]
WEEKLY = {"frequency": "weekly", "weekdays": [1, 4], "time": "09:00", "timezone": "Asia/Kolkata"}


def etag(version: int) -> str:
    return f'W/"{version}"'


def body(recipients: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    return {
        "name": "Weekly order book",
        "target": {"kind": "report", "report_key": "order-book", "saved_view_id": None},
        "cadence": WEEKLY,
        "format": "xlsx",
        "recipients": recipients,
        "subject": "Order book",
        "skip_if_empty": True,
        **kw,
    }


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as session:
        return list((await session.execute(text(statement), params)).all())


async def user_id(ws: Workspace, headers: Headers) -> str:
    subject = headers["Authorization"].rsplit(":", 1)[1]
    [(uid,)] = await sql(
        ws,
        "SELECT u.id FROM users u JOIN memberships m ON m.user_id = u.id WHERE u.email = :e",
        e=f"{subject}@example.test",
    )
    return str(uid)


async def make(
    client: httpx.AsyncClient, headers: Headers, recipients: list[dict[str, Any]], **kw: Any
) -> dict[str, Any]:
    return await ok(await client.post(URL, json=body(recipients, **kw), headers=headers), 201)


async def patch(
    client: httpx.AsyncClient, headers: Headers, s: dict[str, Any], change: dict[str, Any]
) -> dict[str, Any]:
    r = await client.patch(
        f"{URL}/{s['id']}", json=change, headers={**headers, "If-Match": etag(s["version"])}
    )
    return await ok(r)


async def fingerprint(ws: Workspace, schedule_id: str) -> str | None:
    [(fp,)] = await sql(
        ws, "SELECT approved_fingerprint FROM report_schedules WHERE id = :i", i=schedule_id
    )
    return fp


async def test_ac1_member_only_active(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    a, b = await ws.add_member(Role.SALES), await ws.add_member(Role.OPERATIONS)
    members = [{"user_id": await user_id(ws, a)}, {"user_id": await user_id(ws, b)}]
    before = datetime.now(UTC)  # noqa: TID251 - compared with the server's clock
    r = await client.post(URL, json=body(members), headers={**owner, "Idempotency-Key": "rs-1"})
    made = await ok(r, 201)
    assert r.headers["ETag"] == etag(1)
    assert (made["status"], made["approval_id"], made["version"]) == ("active", None, 1)
    assert [x["external"] for x in made["recipients"]] == [False, False]
    assert all(x["email"].endswith("@example.test") for x in made["recipients"])
    assert made["cadence"] == {**WEEKLY, "day_of_month": None}
    # The next Monday or Thursday, 09:00 in Kolkata = 03:30Z.
    nxt = datetime.fromisoformat(made["next_run_at"])
    assert (nxt.astimezone(UTC).hour, nxt.minute) == (3, 30)
    assert nxt.astimezone(UTC).isoweekday() in (1, 4)
    assert before < nxt <= before + timedelta(days=4, hours=1)
    assert made["created_by"] == str(ws.owner_id)
    assert made["skip_if_empty"] is True
    approvals = await sql(
        ws,
        "SELECT id FROM approvals WHERE subject_type = 'report_schedule' AND subject_id = :i",
        i=made["id"],
    )
    assert approvals == []
    audit = await sql(
        ws,
        "SELECT action, summary FROM audit_log WHERE subject_type = 'report_schedule'"
        " AND subject_id = :i",
        i=made["id"],
    )
    assert audit == [("create", "Added report schedule Weekly order book")]
    events = await sql(ws, "SELECT type FROM domain_events WHERE subject_id = :i", i=made["id"])
    assert events == [("report_schedule.created",)]
    # Redelivery with the same key returns the same schedule and writes nothing more.
    again = await client.post(URL, json=body(members), headers={**owner, "Idempotency-Key": "rs-1"})
    assert (await ok(again, 201))["id"] == made["id"]
    listed = await ok(await client.get(URL, headers=owner))
    assert [s["id"] for s in listed["items"]] == [made["id"]]
    got = await client.get(f"{URL}/{made['id']}", headers=owner)
    assert (await ok(got))["id"] == made["id"]
    assert got.headers["ETag"] == etag(1)
    # Filters.
    by_report = await ok(await client.get(URL, params={"report_key": "order-book"}, headers=owner))
    assert len(by_report["items"]) == 1
    other = await ok(await client.get(URL, params={"report_key": "lc"}, headers=owner))
    assert other["items"] == []
    paused = await ok(await client.get(URL, params={"status": "paused"}, headers=owner))
    assert paused["items"] == []


async def test_ac2_external_needs_approval(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    sales = await ws.add_member(Role.SALES)
    sales_id = await user_id(ws, sales)
    recipients = [{"user_id": sales_id, "email": "ignored@x.example"}, {"email": "rm@bank.example"}]
    made = await make(client, owner, recipients)
    assert made["status"] == "pending_approval"
    assert made["next_run_at"] is None
    assert made["approval_id"] is not None
    assert [(x["user_id"], x["external"]) for x in made["recipients"]] == [
        (sales_id, False),
        (None, True),
    ]
    assert made["recipients"][0]["email"] != "ignored@x.example"
    approval = await ok(await client.get(f"{APPROVALS}/{made['approval_id']}", headers=owner))
    assert approval["action_type"] == "approve_report_schedule"
    assert approval["action_label"] == "Approve a scheduled report to outside recipients"
    assert approval["never_automatic"] is True
    assert approval["route"] == "require_approval"
    assert (approval["subject_type"], approval["subject_id"]) == ("report_schedule", made["id"])
    assert approval["payload"]["external_emails"] == ["rm@bank.example"]
    assert "rm@bank.example" in approval["summary"]
    decisions = await ok(await client.get(APPROVALS, params={"tab": "decisions"}, headers=owner))
    assert made["approval_id"] in [a["id"] for a in decisions["items"]]
    # AC9: "allow similar" can't make it automatic.
    similar = await client.post(
        f"{APPROVALS}/{made['approval_id']}/approve", json={"allow_similar": True}, headers=owner
    )
    assert similar.status_code == 400, similar.text
    assert similar.json()["detail"] == copy.APPROVAL_ERRORS["allow_similar_never"]

    r = await client.post(f"{APPROVALS}/{made['approval_id']}/approve", json={}, headers=owner)
    assert (await ok(r))["status"] == "approved"
    active = await ok(await client.get(f"{URL}/{made['id']}", headers=owner))
    assert active["status"] == "active"
    assert active["next_run_at"] is not None
    assert active["version"] == 2
    assert await fingerprint(ws, made["id"]) is not None

    rejected = await make(client, owner, [{"email": "desk@buyer.example"}], name="To buyer")
    r = await client.post(
        f"{APPROVALS}/{rejected['approval_id']}/reject",
        json={"reason": "Not a known address"},
        headers=owner,
    )
    await ok(r)
    seen = await ok(await client.get(f"{URL}/{rejected['id']}", headers=owner))
    assert (seen["status"], seen["rejection_reason"], seen["next_run_at"]) == (
        "rejected",
        "Not a known address",
        None,
    )
    assert await fingerprint(ws, rejected["id"]) is None
    events = await sql(
        ws,
        "SELECT type FROM domain_events WHERE subject_type = 'report_schedule' ORDER BY created_at",
    )
    assert ("report_schedule.approved",) in events
    assert ("report_schedule.rejected",) in events


async def test_ac3_changes_reapprove(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    made = await make(client, owner, [{"email": "rm@bank.example"}])
    await ok(
        await client.post(f"{APPROVALS}/{made['approval_id']}/approve", json={}, headers=owner)
    )
    s = await ok(await client.get(f"{URL}/{made['id']}", headers=owner))
    approved = await fingerprint(ws, s["id"])

    # The cadence alone: still active, same approval.
    s = await patch(client, owner, s, {"cadence": {**WEEKLY, "weekdays": [5], "time": "18:00"}})
    assert (s["status"], s["approval_id"]) == ("active", made["approval_id"])
    assert s["next_run_at"] is not None
    assert await fingerprint(ws, s["id"]) == approved

    # The subject is content: asked again.
    s = await patch(client, owner, s, {"subject": "Order book (Friday)"})
    assert s["status"] == "pending_approval"
    assert s["next_run_at"] is None
    second = s["approval_id"]
    assert second != made["approval_id"]

    # While pending, the outside recipients change: the pending one is cancelled for a new one.
    s = await patch(client, owner, s, {"recipients": [{"email": "ops@bank.example"}]})
    third = s["approval_id"]
    assert s["status"] == "pending_approval"
    assert third != second
    old = await ok(await client.get(f"{APPROVALS}/{second}", headers=owner))
    assert old["status"] == "cancelled"
    refused = await client.post(f"{APPROVALS}/{second}/approve", json={}, headers=owner)
    assert refused.status_code == 409, refused.text
    assert refused.json()["details"] == {"status": "cancelled"}
    still = await ok(await client.get(f"{URL}/{s['id']}", headers=owner))
    assert (still["status"], still["approval_id"]) == ("pending_approval", third)

    # The format too.
    s = await patch(client, owner, still, {"format": "pdf"})
    fourth = s["approval_id"]
    assert fourth != third
    await ok(await client.post(f"{APPROVALS}/{fourth}/approve", json={}, headers=owner))
    s = await ok(await client.get(f"{URL}/{s['id']}", headers=owner))
    assert s["status"] == "active"
    assert await fingerprint(ws, s["id"]) not in (None, approved)


async def test_ac5_target_and_recipient_rules(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    owner = ws.headers()
    sales = await ws.add_member(Role.SALES)
    me = [{"user_id": str(ws.owner_id)}]

    async def refused(status: int, data: dict[str, Any], headers: Headers = owner) -> str:
        r = await client.post(URL, json=data, headers=headers)
        assert r.status_code == status, r.text
        code: str = r.json()["details"]["code"]
        return code

    widget = {
        "kind": "kpi",
        "title": "Open orders",
        "report_key": "order-book",
        "saved_view_id": None,
        "filters": {},
        "measure": "balance_value_base",
        "group_by": None,
        "chart_kind": None,
        "compare": None,
        "size": "s",
    }
    personal = await ok(
        await client.post(
            f"{API}/dashboards", json={"name": "Mine", "widgets": [widget]}, headers=sales
        ),
        201,
    )
    team = await ok(
        await client.post(
            f"{API}/dashboards",
            json={"name": "Team", "scope": "team", "widgets": [widget]},
            headers=owner,
        ),
        201,
    )
    theirs = {"kind": "dashboard", "dashboard_id": personal["id"]}
    assert await refused(403, body(me, target=theirs, format="pdf")) == "target_not_readable"
    missing = {"kind": "dashboard", "dashboard_id": str(uuid.uuid4())}
    assert await refused(404, body(me, target=missing, format="pdf")) == "dashboard_not_found"
    ours = {"kind": "dashboard", "dashboard_id": team["id"]}
    assert await refused(422, body(me, target=ours, format="csv")) == "format_not_supported"
    made = await make(client, owner, me, target=ours, format="pdf")
    assert made["target"] == ours
    unknown = {"kind": "report", "report_key": "no-such-report"}
    assert await refused(422, body(me, target=unknown)) == "unknown_report"
    outsider = [{"user_id": str(other_ws.owner_id)}]
    assert await refused(422, body(outsider)) == "recipient_not_member"
    bad = {"frequency": "monthly", "day_of_month": 31, "time": "09:00"}
    assert await refused(422, body(me, cadence=bad)) == "cadence_invalid"
    too_many = [{"email": f"r{i}@x.example"} for i in range(21)]
    assert (await client.post(URL, json=body(too_many), headers=owner)).status_code == 422
    long_subject = body(me, subject="x" * 201)
    assert (await client.post(URL, json=long_subject, headers=owner)).status_code == 422
    # An address that is an active member's counts as that member.
    sales_email = f"{sales['Authorization'].rsplit(':', 1)[1]}@example.test"
    as_member = await make(client, owner, [{"email": sales_email.upper()}], name="By email")
    assert as_member["status"] == "active"
    assert as_member["recipients"][0]["user_id"] == await user_id(ws, sales)


async def test_ac6_pause_resume_archive_restore(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    made = await make(client, h, [{"user_id": str(ws.owner_id)}])
    path = f"{URL}/{made['id']}"
    assert (await client.post(f"{path}/pause", headers=h)).status_code == 428
    assert (
        await client.post(f"{path}/pause", headers={**h, "If-Match": etag(9)})
    ).status_code == 412
    r = await client.post(f"{path}/pause", headers={**h, "If-Match": etag(1)})
    paused = await ok(r)
    assert (paused["status"], paused["next_run_at"], paused["version"]) == ("paused", None, 2)
    assert r.headers["ETag"] == etag(2)
    # Status before version: pausing again is the meaningful 409, whatever the ETag.
    again = await client.post(f"{path}/pause", headers={**h, "If-Match": etag(1)})
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "schedule_not_active"
    resumed = await ok(await client.post(f"{path}/resume", headers={**h, "If-Match": etag(2)}))
    assert resumed["status"] == "active"
    assert resumed["next_run_at"] is not None
    not_paused = await client.post(f"{path}/resume", headers={**h, "If-Match": etag(3)})
    assert not_paused.json()["details"]["code"] == "schedule_not_paused"

    assert (await client.delete(path, headers=h)).status_code == 428
    assert (await client.delete(path, headers={**h, "If-Match": etag(1)})).status_code == 412
    gone = await client.delete(path, headers={**h, "If-Match": etag(3)})
    assert gone.status_code == 204
    archived = await ok(await client.get(path, headers=h))
    assert (archived["archived_at"] is not None, archived["next_run_at"]) == (True, None)
    assert archived["status"] == "active"
    assert (await ok(await client.get(URL, headers=h)))["items"] == []
    listed = await ok(await client.get(URL, params={"include_archived": "true"}, headers=h))
    assert [s["id"] for s in listed["items"]] == [made["id"]]
    viewer = await ws.add_member(Role.VIEWER)
    hidden = await client.get(URL, params={"include_archived": "true"}, headers=viewer)
    assert hidden.status_code == 403
    for r in (
        await client.patch(path, json={"name": "x"}, headers={**h, "If-Match": etag(4)}),
        await client.post(f"{path}/pause", headers={**h, "If-Match": etag(4)}),
        await client.delete(path, headers={**h, "If-Match": etag(4)}),
    ):
        assert r.status_code == 409
        assert r.json()["details"]["code"] == "subject_archived"
    assert (
        await client.post(f"{path}/restore", headers={**h, "If-Match": etag(1)})
    ).status_code == 412
    restored = await ok(await client.post(f"{path}/restore", headers={**h, "If-Match": etag(4)}))
    assert (restored["status"], restored["archived_at"]) == ("active", None)
    assert restored["next_run_at"] is not None
    twice = await client.post(f"{path}/restore", headers={**h, "If-Match": etag(5)})
    assert twice.status_code == 409
    assert twice.json()["details"]["code"] == "not_archived"

    # A pending schedule comes back pending; a rejected one can't be resumed.
    pending = await make(client, h, [{"email": "rm@bank.example"}], name="Pending")
    p = f"{URL}/{pending['id']}"
    assert (await client.delete(p, headers={**h, "If-Match": etag(1)})).status_code == 204
    back = await ok(await client.post(f"{p}/restore", headers={**h, "If-Match": etag(2)}))
    assert (back["status"], back["approval_id"]) == ("pending_approval", pending["approval_id"])
    await ok(
        await client.post(
            f"{APPROVALS}/{pending['approval_id']}/reject", json={"reason": "no"}, headers=h
        )
    )
    current = await ok(await client.get(p, headers=h))
    r = await client.post(f"{p}/resume", headers={**h, "If-Match": etag(current["version"])})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "schedule_rejected"

    events = await sql(ws, "SELECT type FROM domain_events WHERE subject_id = :i", i=made["id"])
    assert sorted(e[0] for e in events) == [
        "report_schedule.archived",
        "report_schedule.created",
        "report_schedule.paused",
        "report_schedule.restored",
        "report_schedule.resumed",
    ]


async def test_ac7_isolation(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    ours = await make(client, ws.headers(), [{"email": "rm@bank.example"}])
    theirs = other_ws.headers()
    assert (await ok(await client.get(URL, headers=theirs)))["items"] == []
    path = f"{URL}/{ours['id']}"
    for r in (
        await client.get(path, headers=theirs),
        await client.patch(path, json={"name": "x"}, headers={**theirs, "If-Match": etag(1)}),
        await client.delete(path, headers={**theirs, "If-Match": etag(1)}),
        await client.post(f"{path}/pause", headers={**theirs, "If-Match": etag(1)}),
        await client.post(f"{path}/resume", headers={**theirs, "If-Match": etag(1)}),
        await client.post(f"{path}/restore", headers={**theirs, "If-Match": etag(1)}),
        await client.get(f"{APPROVALS}/{ours['approval_id']}", headers=theirs),
    ):
        assert r.status_code == 404, (r.request.method, r.request.url, r.text)
    rows = await sql(other_ws, "SELECT count(*) FROM report_schedules")
    assert rows == [(0,)]
    unchanged = await ok(await client.get(path, headers=ws.headers()))
    assert (unchanged["version"], unchanged["name"]) == (1, "Weekly order book")


async def test_ac8_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    creator = await ws.add_member(Role.SALES)
    colleague = await ws.add_member(Role.SALES)
    viewer = await ws.add_member(Role.VIEWER)
    made = await make(client, creator, [{"user_id": await user_id(ws, creator)}])
    path = f"{URL}/{made['id']}"
    # Any member reads it.
    assert (await ok(await client.get(path, headers=viewer)))["id"] == made["id"]
    for headers in (colleague, viewer):
        for r in (
            await client.patch(path, json={"name": "x"}, headers={**headers, "If-Match": etag(1)}),
            await client.post(f"{path}/pause", headers={**headers, "If-Match": etag(1)}),
            await client.delete(path, headers={**headers, "If-Match": etag(1)}),
        ):
            assert r.status_code == 403, r.text
            assert r.json()["details"]["code"] == "schedule_change_not_allowed"
    renamed = await patch(client, creator, made, {"name": "Mine, renamed"})
    assert renamed["name"] == "Mine, renamed"
    # A workspace admin (settings:manage) may change anyone's.
    paused = await ok(await client.post(f"{path}/pause", headers={**owner, "If-Match": etag(2)}))
    assert paused["status"] == "paused"
    # Deciding the approval needs approvals:decide: a viewer can't.
    pending = await make(client, creator, [{"email": "rm@bank.example"}], name="Outside")
    r = await client.post(f"{APPROVALS}/{pending['approval_id']}/approve", json={}, headers=viewer)
    assert r.status_code == 403
