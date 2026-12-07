"""The "done for you" digest (#589, ADR 0210 §5.3, ADR 0459 part 2c): the first automatic action
after a slot schedules one `autonomy.digest` timer; when it fires, the automatic approvals of its
window become one `autonomy.digest_ready` event and a notice to owners and admins."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, text

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.approval_constants import (
    ApprovalRoute,
    ApprovalStatus,
    RecipientClass,
    RouteReason,
)
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.audit import DomainEvent
from app.models.notification import Notification
from app.models.outbox import Timer
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.autonomy_digest import AutonomyDigestRepository
from app.repositories.unit_of_work import UnitOfWork
from app.schemas.approval import PersonSendCreate, ProposalOutcome
from app.services.approval_service import ApprovalService
from app.services.autonomy_digest import (
    DIGEST_EVENT,
    DIGEST_MAX_ITEMS,
    DIGEST_TIMER,
    handle_autonomy_digest,
    schedule_digest,
)
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob, default_registry
from tests.ai_switches import turn_off
from tests.integration.approvals.conftest import (
    Recipient,
    actor,
    human_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
    set_policy,
    settings,
)
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.usefixtures("frozen")

KOLKATA = "Asia/Kolkata"
# 10:00 in Kolkata, and the 18:00 slot of that day / the previous day's slot.
MORNING = datetime(2026, 12, 1, 4, 30, tzinfo=UTC)
# 13:00 in Kolkata: the 18:00 slot is next under both daily and twice_daily.
AFTERNOON = datetime(2026, 12, 1, 7, 30, tzinfo=UTC)
SLOT = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)
PREVIOUS = datetime(2026, 11, 30, 12, 30, tzinfo=UTC)


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def configure(ws: Workspace, *, tz: str = KOLKATA, digest: str | None = "daily") -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE tenants SET timezone = :tz WHERE id = :id"), {"tz": tz, "id": ws.tenant_id}
        )
        if digest is not None:
            row = await AIWorkspaceSettingsRepository(s).get_or_create_locked(
                tenant_id=ws.tenant_id, actor_id=None
            )
            row.digest = digest


async def set_digest(ws: Workspace, digest: str) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await AIWorkspaceSettingsRepository(s).get_or_create_locked(
            tenant_id=ws.tenant_id, actor_id=None
        )
        row.digest = digest


async def set_daily_cap(ws: Workspace, cap: int) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await AIWorkspaceSettingsRepository(s).get_or_create_locked(
            tenant_id=ws.tenant_id, actor_id=None
        )
        row.daily_auto_cap = cap


async def ready(ws: Workspace) -> Recipient:
    """A regular forwarder already contacted, with an "act then tell" policy: automatic."""
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    await set_policy(ws)
    return r


async def automatic(ws: Workspace, r: Recipient, **overrides: Any) -> ProposalOutcome:
    outcome = await propose(ws, proposal(r, **overrides))
    assert outcome.route is ApprovalRoute.AUTO_WITH_UNDO, outcome.route_reason
    return outcome


async def timers(ws: Workspace) -> list[Timer]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.kind == DIGEST_TIMER).order_by(Timer.due_at)
        return list((await s.execute(stmt)).scalars())


async def digest_events(ws: Workspace) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == DIGEST_EVENT)
        return list((await s.execute(stmt)).scalars())


async def digest_notes(ws: Workspace) -> list[Notification]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(Notification).where(Notification.kind == "autonomy_digest")
        return list((await s.execute(stmt)).scalars())


async def fire(ws: Workspace, at: datetime = SLOT) -> int:
    with clock.frozen_at(at):
        report = await TimerDispatchService(ws.sessions, default_registry()).fire_due(
            sys_ctx(ws), now=at
        )
    assert report.failed == 0
    return report.fired


# ---------------------------------------------------------------- AC1


async def test_ac1_automatic_action_schedules_one_timer_per_slot(ws: Workspace) -> None:
    await configure(ws)
    pending_recipient = await make_recipient(ws, roles=("supplier",))
    await mark_contacted(ws, pending_recipient)
    r = await ready(ws)
    with clock.frozen_at(MORNING):
        # A proposal that goes to a person schedules nothing.
        asked = await propose(ws, proposal(pending_recipient))
        assert asked.route is ApprovalRoute.REQUIRE_APPROVAL
        assert await timers(ws) == []

        await automatic(ws, r)
        [timer] = await timers(ws)
        assert timer.status == "pending"
        assert timer.due_at == SLOT
        assert timer.subject_type == "autonomy_digest"
        assert timer.subject_id == ws.tenant_id
        assert timer.payload == {"since": "2026-11-30T12:30:00+00:00"}
        assert timer.dedupe_key == f"autonomy.digest:{ws.tenant_id}:1796128200"

        # Two more in the same slot share the timer.
        await automatic(ws, r)
        await automatic(ws, r)
        assert [t.id for t in await timers(ws)] == [timer.id]

    # The next day's action lands in the next slot.
    with clock.frozen_at(MORNING + timedelta(days=1)):
        await automatic(ws, r)
    assert [t.due_at for t in await timers(ws)] == [SLOT, SLOT + timedelta(days=1)]


# ---------------------------------------------------------------- AC2


async def test_ac2_digest_lists_window_items_once(ws: Workspace) -> None:
    await configure(ws)
    admin = await ws.add_member(Role.ADMIN)
    await ws.add_member(Role.SALES)
    owner = await actor(ws)
    r = await ready(ws)
    with clock.frozen_at(MORNING):
        first = await automatic(ws, r, summary="Reminder: SI for SHP-0042")
    with clock.frozen_at(MORNING + timedelta(minutes=1)):
        second = await automatic(ws, r, summary="Reminder: BL for SHP-0043")
        # The second one is undone inside its window.
        assert second.outbox_item_id is not None
        ctx = human_ctx(ws, owner)
        async with tenant_session(ctx, ws.sessions) as s:
            await ApprovalService(ctx, ApprovalRepositories.on(s), settings=settings()).undo(
                second.outbox_item_id, owner
            )
    with clock.frozen_at(MORNING + timedelta(minutes=2)):
        third = await automatic(ws, r, summary="Reminder: VGM for SHP-0044")

    assert await fire(ws, SLOT - timedelta(minutes=1)) == 0  # not due yet
    assert await fire(ws) == 1

    [event] = await digest_events(ws)
    assert event.subject_type == "autonomy_digest"
    assert event.subject_id == ws.tenant_id
    assert event.actor_type == "system"
    payload = event.payload
    assert (payload["since"], payload["until"]) == (PREVIOUS.isoformat(), SLOT.isoformat())
    assert (payload["schedule"], payload["count"]) == ("daily", 3)
    assert payload["line"] == "Done for you: 3 actions since the last digest"
    items = payload["items"]
    # Newest first.
    assert [i["approval_id"] for i in items] == [str(o.approval.id) for o in (third, second, first)]
    by_id = {i["approval_id"]: i for i in items}
    assert by_id[str(second.approval.id)]["status"] == "cancelled"
    assert by_id[str(first.approval.id)]["status"] == "approved"
    assert by_id[str(first.approval.id)]["outbox_item_id"] == str(first.outbox_item_id)
    assert by_id[str(first.approval.id)]["summary"] == "Reminder: SI for SHP-0042"
    assert by_id[str(first.approval.id)]["automation"] == "follow_ups"
    assert by_id[str(first.approval.id)]["action_type"] == "send_reminder"
    assert not any(i["undo_open"] for i in items)

    admin_user = await actor(ws, admin)
    notes = await digest_notes(ws)
    assert sorted(n.recipient_id for n in notes) == sorted([owner.user_id, admin_user.user_id])
    for n in notes:
        assert n.title == "What ran on its own: 3"
        assert n.body is not None
        assert n.body.startswith("Reminder: VGM for SHP-0044; ")
        assert (n.subject_type, n.subject_id) == ("autonomy_digest", ws.tenant_id)

    # The same job again (a redelivery) writes nothing more.
    await run_handler(ws, job(ws, SLOT, since=PREVIOUS))
    assert len(await digest_events(ws)) == 1
    assert len(await digest_notes(ws)) == 2
    # The window is closed at the slot: a later item belongs to the next digest.
    assert (await timers(ws))[0].status == "fired"


async def test_ac2_email_is_on_by_default_for_the_digest() -> None:
    from app.core.record_constants import EMAIL_BY_DEFAULT, NotificationKind
    from app.services.notification_prefs import channels_for

    assert NotificationKind.AUTONOMY_DIGEST in EMAIL_BY_DEFAULT
    assert NotificationKind.TASK_ASSIGNED in EMAIL_BY_DEFAULT
    assert channels_for(None, NotificationKind.AUTONOMY_DIGEST) == (True, True)


# ---------------------------------------------------------------- AC3


def job(ws: Workspace, until: datetime, since: datetime | None = None) -> TimerJob:
    return TimerJob(
        id=uuid.uuid4(),
        kind=DIGEST_TIMER,
        subject_type="autonomy_digest",
        subject_id=ws.tenant_id,
        due_at=until,
        payload={"since": (since or until - timedelta(days=1)).isoformat()},
    )


async def run_handler(ws: Workspace, timer_job: TimerJob) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await handle_autonomy_digest(sys_ctx(ws), UnitOfWork(s), timer_job)


async def test_ac3_empty_window_and_off_send_nothing(ws: Workspace, other_ws: Workspace) -> None:
    # Empty window: the only automatic item was decided exactly at `since`, before the window.
    await configure(ws)
    r = await ready(ws)
    with clock.frozen_at(PREVIOUS):
        await automatic(ws, r)
    assert await fire(ws) == 1
    assert await digest_events(ws) == []
    assert await digest_notes(ws) == []

    # The setting turned off after the action was taken: the timer fires and does nothing.
    await configure(other_ws)
    r2 = await ready(other_ws)
    with clock.frozen_at(MORNING):
        await automatic(other_ws, r2)
    assert len(await timers(other_ws)) == 1
    await set_digest(other_ws, "off")
    assert await fire(other_ws) == 1
    assert await digest_events(other_ws) == []
    assert await digest_notes(other_ws) == []


async def test_ac3_off_when_the_action_happens_schedules_no_timer(ws: Workspace) -> None:
    await configure(ws, digest="off")
    r = await ready(ws)
    with clock.frozen_at(MORNING):
        await automatic(ws, r)
    assert await timers(ws) == []


async def test_ac3_no_settings_row_uses_the_daily_default(ws: Workspace) -> None:
    await configure(ws, digest=None)
    r = await ready(ws)
    with clock.frozen_at(MORNING):
        await automatic(ws, r)
    assert [t.due_at for t in await timers(ws)] == [SLOT]


async def test_ac3_a_timer_keeps_its_stored_window_after_the_setting_changes(
    ws: Workspace,
) -> None:
    await configure(ws)
    r = await ready(ws)
    with clock.frozen_at(MORNING):
        await automatic(ws, r)
    await set_digest(ws, "weekly")
    assert await fire(ws) == 1
    [event] = await digest_events(ws)
    assert event.payload["schedule"] == "weekly"
    assert (event.payload["since"], event.payload["until"]) == (
        PREVIOUS.isoformat(),
        SLOT.isoformat(),
    )
    assert event.payload["count"] == 1


async def test_ac3_window_is_closed_at_until_and_open_at_since(ws: Workspace) -> None:
    await configure(ws)
    r = await ready(ws)
    with clock.frozen_at(MORNING):
        await automatic(ws, r)
    # Decided exactly at `until` belongs to this digest.
    await run_handler(ws, job(ws, MORNING))
    [event] = await digest_events(ws)
    assert event.payload["count"] == 1
    # A second later goes to the next one: a window ending one second earlier is empty.
    await run_handler(ws, job(ws, MORNING - timedelta(seconds=1)))
    assert len(await digest_events(ws)) == 1
    # And a window starting exactly there excludes it.
    await run_handler(ws, job(ws, MORNING + timedelta(days=1), since=MORNING))
    assert len(await digest_events(ws)) == 1


async def test_a_pending_slot_timer_keeps_its_first_since(ws: Workspace) -> None:
    await configure(ws, digest="twice_daily")
    r = await ready(ws)
    with clock.frozen_at(AFTERNOON):
        await automatic(ws, r)
    [first] = await timers(ws)
    await set_digest(ws, "daily")
    with clock.frozen_at(AFTERNOON + timedelta(minutes=1)):
        await automatic(ws, r)
    [again] = await timers(ws)
    assert again.id == first.id
    assert again.payload == first.payload == {"since": "2026-12-01T06:30:00+00:00"}


async def test_two_first_actions_of_a_slot_race_without_losing_either(ws: Workspace) -> None:
    """The loser of the unique dedupe key must not roll back its automatic run."""
    await configure(ws)
    r = await ready(ws)
    slot_key = f"{DIGEST_TIMER}:{ws.tenant_id}:{int(SLOT.timestamp())}"
    with clock.frozen_at(MORNING):
        async with tenant_session(sys_ctx(ws), ws.sessions) as first:
            await schedule_digest(
                sys_ctx(ws), AutonomyDigestRepository(first), KOLKATA, MORNING, "daily"
            )
            # The second one starts while the first one's insert is still uncommitted: it sees
            # no timer, blocks on the unique key, then fails once the first commits.
            second = asyncio.create_task(automatic(ws, r))
            await asyncio.sleep(0.5)
            assert not second.done()
    outcome = await second
    assert outcome.outbox_item_id is not None
    [timer] = await timers(ws)
    assert timer.dedupe_key == slot_key
    # Two truly concurrent proposals too.
    with clock.frozen_at(MORNING + timedelta(days=1)):
        results = await asyncio.gather(automatic(ws, r), automatic(ws, r))
    assert all(o.outbox_item_id is not None for o in results)
    assert len(await timers(ws)) == 2


# ---------------------------------------------------------------- AC5


async def test_ac5_digest_is_per_tenant(ws: Workspace, other_ws: Workspace) -> None:
    for w in (ws, other_ws):
        await configure(w)
    r, r_other = await ready(ws), await ready(other_ws)
    with clock.frozen_at(MORNING):
        await automatic(ws, r, summary="Mine")
        await automatic(other_ws, r_other, summary="Theirs 1")
        await automatic(other_ws, r_other, summary="Theirs 2")

    assert (await timers(ws))[0].subject_id == ws.tenant_id
    assert (await timers(other_ws))[0].subject_id == other_ws.tenant_id
    assert await fire(ws) == 1
    [event] = await digest_events(ws)
    assert event.payload["count"] == 1
    assert [i["summary"] for i in event.payload["items"]] == ["Mine"]
    # The other workspace's timer is still waiting, and has its own two.
    assert await digest_events(other_ws) == []
    assert await fire(other_ws) == 1
    [other_event] = await digest_events(other_ws)
    assert other_event.payload["count"] == 2
    assert {i["summary"] for i in other_event.payload["items"]} == {"Theirs 1", "Theirs 2"}
    notes = await digest_notes(other_ws)
    assert {n.recipient_id for n in notes} == {(await actor(other_ws)).user_id}


# ---------------------------------------------------------------- AC6


async def test_ac6_run_automatically_unchanged_and_ai_off(ws: Workspace) -> None:
    await configure(ws)
    r = await ready(ws)
    with clock.frozen_at(MORNING):
        outcome = await automatic(ws, r)
        assert outcome.route_reason is RouteReason.POLICY_ALLOWS
        assert outcome.undo_until == MORNING + timedelta(seconds=30)
        assert outcome.outbox_item_id is not None
        assert outcome.approval.status is ApprovalStatus.APPROVED
        assert outcome.approval.outbox_item_id == outcome.outbox_item_id
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await s.get(Approval, outcome.approval.id)
        assert row is not None
        assert row.decided_by is None
        assert row.autonomy_policy_id is not None

    # With AI off, a person's own send and a person's approval schedule no digest timer.
    other = await make_recipient(ws, name="Second Forwarder")
    await mark_contacted(ws, other)
    await set_policy(ws, recipient_class=RecipientClass.SUPPLIER)
    await turn_off(ws.sessions, ws.tenant_id, *AIFeature)
    for pending in await timers(ws):
        async with tenant_session(sys_ctx(ws), ws.sessions) as s:
            await s.execute(text("DELETE FROM timers WHERE id = :id"), {"id": pending.id})
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    with clock.frozen_at(MORNING):
        async with tenant_session(ctx, ws.sessions) as s:
            sent = await ApprovalService(ctx, ApprovalRepositories.on(s)).record_person_send(
                PersonSendCreate.model_validate(
                    {
                        "action_type": "send_message",
                        "summary": "Booking details for EXP-0418",
                        "channel": "email",
                        "recipient_party_id": other.party_id,
                        "recipient_contact_ids": [other.contact_id],
                        "payload": {"subject": "EXP-0418", "body": "Hi Ravi, details below."},
                        "reasoning": {
                            "trigger": "Written by a person",
                            "reasoning": "Written by a person",
                            "if_approved": "Sent",
                        },
                    }
                ),
                owner,
                confirm_first_contact=True,
            )
        assert sent.approval.route is ApprovalRoute.SENT_BY_PERSON
    assert await timers(ws) == []


# ---------------------------------------------------------------- AC7


async def test_ac7_digest_caps_items_at_50(ws: Workspace) -> None:
    await configure(ws)
    r = await ready(ws)
    # The daily caps (#590) would hold the 21st item; this test is about the digest's own cap.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(text("UPDATE autonomy_policies SET max_auto_per_day = 1000"))
    await set_daily_cap(ws, 1000)
    total = DIGEST_MAX_ITEMS + 5
    for n in range(total):
        with clock.frozen_at(MORNING + timedelta(seconds=n)):
            await automatic(ws, r, summary=f"Reminder {n:03d}")
    assert await fire(ws) == 1
    [event] = await digest_events(ws)
    assert event.payload["count"] == total
    items = event.payload["items"]
    assert len(items) == DIGEST_MAX_ITEMS
    # The 50 newest, newest first.
    assert [i["summary"] for i in items] == [f"Reminder {n:03d}" for n in range(total - 1, 4, -1)]
    [note] = [n for n in await digest_notes(ws)]
    assert note.title == f"What ran on its own: {total}"
    assert note.body == "; ".join(f"Reminder {n:03d}" for n in range(total - 1, total - 6, -1))
