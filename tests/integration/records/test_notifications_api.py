"""Notifications from domain events: the rules table, preferences, read state, the live push,
email through the outbox (never direct) and the daily digest."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import NotificationEmailSender
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import EventRepository
from app.repositories.unit_of_work import UnitOfWork
from app.services.outbox_dispatcher import OutboxDispatcher
from app.services.record_timers import handle_digest
from app.services.timer_handlers import TimerJob, registry
from tests.integration.approvals.conftest import make_recipient, proposal, propose
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ctx_for, member_id, ok, party, rows, shipment

pytestmark = pytest.mark.asyncio
URL = f"{API}/notifications"
PREFS = f"{API}/me/notification-preferences"


async def _event(
    ws: Workspace,
    type_: str,
    subject_type: str,
    subject_id: uuid.UUID | None,
    payload: dict[str, Any],
    actor: TenantContext | None = None,
) -> None:
    ctx = actor or TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        await EventRepository(s).append(
            ctx, type=type_, subject_type=subject_type, subject_id=subject_id, payload=payload
        )


async def _mine(client: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = (await ok(await client.get(URL, headers=headers)))["items"]
    return items


async def test_assigning_a_task_notifies_the_assignee_by_app_and_email(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws, "Busan Synthetic Co")
    task = await ok(
        await client.post(
            f"{API}/tasks",
            json={
                "subject_type": "party",
                "subject_id": p["id"],
                "title": "Confirm terms",
                "assignee_user_id": str(ops_id),
            },
            headers=ws.headers(),
        ),
        201,
    )
    [n] = await _mine(client, ops)
    assert n["kind"] == "task_assigned"
    assert n["title"] == "Synthetic Owner assigned you a task"
    assert n["body"] == "Confirm terms · Busan Synthetic Co"
    # Email by default for assignments: an outbox item, never a direct send.
    outbox = await rows(
        ws,
        "SELECT kind, payload->>'to', idempotency_key, status FROM outbox WHERE subject_id = :id",
        id=uuid.UUID(n["id"]),
    )
    assert len(outbox) == 1
    assert outbox[0][0] == "notification.email"
    assert outbox[0][1].endswith("@example.test")
    assert outbox[0][2] == f"notification:{n['id']}"
    assert outbox[0][3] == "pending"
    # The dispatcher carries it out through the system mailer, once.
    mailer = FakeSystemMailer()
    dispatcher = OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        actions={"notification.email": NotificationEmailSender(mailer)},
    )
    report = await dispatcher.dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    assert next(iter(mailer.sent.values())).subject == n["title"]
    assert (await dispatcher.dispatch_tenant(ws.tenant_id)).sent == 0
    # Reassigning to yourself tells nobody.
    r = await client.patch(
        f"{API}/tasks/{task['id']}",
        json={"assignee_user_id": str(ws.owner_id)},
        headers={**ws.headers(), "If-Match": f'W/"{task["version"]}"'},
    )
    await ok(r)
    assert await _mine(client, ws.headers()) == []


async def test_shipment_task_assignment_notifies_from_the_coordinators_event(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A shipment task is written by the coordinator (`shipment.task_added`, not `task.created`);
    that event notifies the assignee too."""
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    s = await shipment(client, ws)
    r = await client.post(
        f"{API}/tasks",
        json={
            "subject_type": "shipment",
            "subject_id": s["id"],
            "title": "Seal check",
            "assignee_user_id": str(ops_id),
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    [n] = await _mine(client, ops)
    assert n["kind"] == "task_assigned"
    assert n["subject_type"] == "shipment"
    assert n["body"] == f"Seal check · {s['ref']}"


async def test_preferences_turn_channels_off_per_kind(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    prefs = await ok(await client.get(PREFS, headers=ops))
    kinds = {k["kind"]: k for k in prefs["kinds"]}
    assert kinds["mention"]["email"] is True
    assert kinds["cutoff_near"]["email"] is False
    assert prefs["version"] == 0
    r = await client.put(
        PREFS,
        json={"channels": {"mention": {"in_app": False, "email": False}}},
        headers=ops,
    )
    saved = await ok(r)
    assert saved["version"] == 1
    assert r.headers["ETag"] == 'W/"1"'
    p = await party(client, ws)
    await ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "party",
                "subject_id": p["id"],
                "body": "hi",
                "mentioned_user_ids": [str(ops_id)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert await _mine(client, ops) == []
    # Stale preferences version.
    r = await client.put(PREFS, json={}, headers={**ops, "If-Match": 'W/"0"'})
    assert r.status_code == 412


async def test_read_one_and_read_all(client: httpx.AsyncClient, ws: Workspace) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    for i in range(3):
        await ok(
            await client.post(
                f"{API}/comments",
                json={
                    "subject_type": "party",
                    "subject_id": p["id"],
                    "body": f"n{i}",
                    "mentioned_user_ids": [str(ops_id)],
                },
                headers=ws.headers(),
            ),
            201,
        )
    items = await _mine(client, ops)
    assert len(items) == 3
    read = await ok(await client.post(f"{URL}/{items[0]['id']}/read", headers=ops))
    assert read["read_at"] is not None
    unread = await ok(await client.get(URL, params={"unread": "true"}, headers=ops))
    assert unread["unread_count"] == 2
    assert len(unread["items"]) == 2
    # Someone else's notification is not found.
    assert (
        await client.post(f"{URL}/{items[1]['id']}/read", headers=ws.headers())
    ).status_code == 404
    assert (await ok(await client.post(f"{URL}/read-all", headers=ops)))["marked"] == 2
    assert (await ok(await client.get(URL, headers=ops)))["unread_count"] == 0


async def test_approval_waiting_reaches_everyone_who_can_decide(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    viewer = await ws.add_member(Role.VIEWER)
    recipient = await make_recipient(ws)
    await propose(ws, proposal(recipient))
    for headers in (ws.headers(), ops):
        kinds = [n["kind"] for n in await _mine(client, headers)]
        assert kinds == ["approval_waiting"]
    assert await _mine(client, viewer) == []
    [n] = await _mine(client, ops)
    assert n["subject_type"] == "approval"
    assert n["title"].startswith("Approval waiting: ")


async def test_cutoff_overdue_alert_and_export_rules(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPS)
    s = await shipment(client, ws)
    sid = uuid.UUID(s["id"])
    # The shipment has no owner yet: cut-off and tracking notices go to nobody.
    await _event(ws, "tracking.alert", "shipment", sid, {"ref": s["ref"], "title": "Rolled"})
    assert await _mine(client, ws.headers()) == []
    async with tenant_session(ctx_for(ws), ws.sessions) as session:
        from sqlalchemy import text

        await session.execute(
            text("UPDATE shipments SET owner_user_id = :u WHERE id = :id"),
            {"u": ws.owner_id, "id": sid},
        )
    await _event(ws, "tracking.alert", "shipment", sid, {"ref": s["ref"], "title": "Rolled"})
    await _event(
        ws,
        "shipment.cutoff_reminder",
        "shipment",
        sid,
        {"cutoff": "vgm", "hours_before": 24, "cutoff_at": clock.now().isoformat()},
    )
    titles = sorted(n["title"] for n in await _mine(client, ws.headers()))
    assert titles == sorted([f"{s['ref']}: Rolled", f"{s['ref']}: VGM cut-off in 24 hours"])
    inv = uuid.uuid4()
    await _event(ws, "invoice.overdue", "invoice", inv, {"ref": "INV-26-001", "label": "Overdue"})
    assert [n["title"] for n in await _mine(client, finance)] == ["Invoice INV-26-001 is overdue"]
    assert await _mine(client, ops) == []  # ops can't read invoices
    ops_id = await member_id(ws, ops)
    await _event(
        ws,
        "export.completed",
        "export",
        uuid.uuid4(),
        {"requested_by": str(ops_id), "resource_label": "Parties", "rows": 3},
    )
    [n] = await _mine(client, ops)
    assert (n["kind"], n["body"]) == ("export_ready", "Parties: 3 rows")


async def test_a_failing_rule_never_breaks_the_write(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import notification_rules

    async def boom(*_: object) -> list[object]:
        raise RuntimeError("rule bug")

    monkeypatch.setitem(notification_rules.RULES, "comment.created", boom)
    p = await party(client, ws)
    r = await client.post(
        f"{API}/comments",
        json={"subject_type": "party", "subject_id": p["id"], "body": "still saved"},
        headers=ws.headers(),
    )
    assert r.status_code == 201


async def test_daily_digest_goes_through_the_outbox_once_a_day(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    await ok(await client.put(PREFS, json={"daily_digest": True, "digest_hour": 7}, headers=ops))
    timers = await rows(
        ws,
        "SELECT kind, due_at, payload FROM timers WHERE subject_id = :id AND kind = 'notification.digest'",
        id=ops_id,
    )
    assert len(timers) == 1
    due = timers[0][1]
    assert due > clock.now()
    assert registry.get("notification.digest") is handle_digest
    # Something unread to summarise.
    p = await party(client, ws)
    await ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "party",
                "subject_id": p["id"],
                "body": "digest me",
                "mentioned_user_ids": [str(ops_id)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    job = TimerJob(
        id=uuid.uuid4(),
        kind="notification.digest",
        subject_type="user",
        subject_id=ops_id,
        due_at=clock.now() + timedelta(minutes=1),
        payload={"digest_hour": 7},
    )
    for _ in range(2):  # a re-delivered timer sends nothing twice
        async with tenant_session(ctx_for(ws), ws.sessions) as s:
            await handle_digest(ctx_for(ws), UnitOfWork(s), job)
    digests = await rows(
        ws,
        "SELECT payload->>'subject', payload->>'body_text' FROM outbox"
        " WHERE subject_id = :id AND idempotency_key LIKE 'digest:%'",
        id=ops_id,
    )
    assert len(digests) == 1
    assert digests[0][0] == "EximFlow: 1 updates for you"
    assert "Synthetic Owner mentioned you" in digests[0][1]
    # The next digest is planned; a timer from an old setting is ignored.
    planned = await rows(
        ws,
        "SELECT count(*) FROM timers WHERE subject_id = :id AND kind = 'notification.digest'",
        id=ops_id,
    )
    assert planned[0][0] >= 1
    stale = TimerJob(
        id=uuid.uuid4(),
        kind="notification.digest",
        subject_type="user",
        subject_id=ops_id,
        due_at=clock.now() + timedelta(days=3),
        payload={"digest_hour": 9},
    )
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await handle_digest(ctx_for(ws), UnitOfWork(s), stale)
    digests = await rows(
        ws,
        "SELECT count(*) FROM outbox WHERE idempotency_key LIKE 'digest:%' AND subject_id = :id",
        id=ops_id,
    )
    assert digests[0][0] == 1


async def test_notifications_are_isolated_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    await ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "party",
                "subject_id": p["id"],
                "body": "x",
                "mentioned_user_ids": [str(ops_id)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    [n] = await _mine(client, ops)
    assert (
        await client.post(f"{URL}/{n['id']}/read", headers=other_ws.headers())
    ).status_code == 404
    assert (await ok(await client.get(URL, headers=other_ws.headers())))["items"] == []


async def test_a_status_change_by_someone_else_alerts_the_shipment_owner(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0071: hold / resume / cancel / close is a shipment alert for the owner, never for the
    person who did it; track moves don't notify."""
    ops = await ws.add_member(Role.OPS)
    s = await shipment(client, ws)
    sid = uuid.UUID(s["id"])
    async with tenant_session(ctx_for(ws), ws.sessions) as session:
        from sqlalchemy import text

        await session.execute(
            text("UPDATE shipments SET owner_user_id = :u WHERE id = :id"),
            {"u": ws.owner_id, "id": sid},
        )
    moves = f"{API}/shipments/{sid}/transitions"
    hold = {"track": "shipment", "to": "on_hold", "reason": "Buyer   asked to wait"}
    await ok(await client.post(moves, json=hold, headers=ops))
    [n] = await _mine(client, ws.headers())
    assert (n["kind"], n["subject_type"], n["subject_id"]) == (
        "shipment_alert",
        "shipment",
        str(sid),
    )
    assert n["title"] == f"{s['ref']}: Put on hold: Buyer asked to wait"
    assert await _mine(client, ops) == []  # the actor isn't told
    # The owner resuming it tells nobody; a correction of a track by someone else neither.
    await ok(
        await client.post(moves, json={"track": "shipment", "to": "open"}, headers=ws.headers())
    )
    await ok(
        await client.post(moves, json={"track": "documents", "to": "in_progress"}, headers=ops)
    )
    assert len(await _mine(client, ws.headers())) == 1
    await ok(
        await client.post(
            moves,
            json={"track": "shipment", "to": "cancelled", "reason": "Order lost"},
            headers=ops,
        )
    )
    titles = sorted(n["title"] for n in await _mine(client, ws.headers()))
    assert titles == [
        f"{s['ref']}: Cancelled: Order lost",
        f"{s['ref']}: Put on hold: Buyer asked to wait",
    ]
