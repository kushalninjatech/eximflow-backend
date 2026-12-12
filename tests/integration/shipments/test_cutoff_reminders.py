"""Cut-off reminders with a frozen clock: they fire at exactly T-48/24/6 h, never twice, move
with the cut-off and stop when the shipment is cancelled (ADR 0022)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import TimerStatus
from app.core.shipment_constants import CutoffKind, MilestoneCode, TimerKind, Track
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.reliability import TimerRepository
from app.repositories.unit_of_work import UnitOfWork
from app.schemas.shipment import BookingCreate, MilestoneRecord, ShipmentLineCreate
from app.services import timer_dispatch_service
from app.services.shipments.proposals import (
    BookingRecorded,
    CutoffChanged,
    CutoffReminderDue,
    LineAdded,
    MilestoneRecorded,
    TransitionRequested,
)
from app.services.timer_dispatch_service import FIRE_TASK, FireReport, TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry, TimerJob, default_registry
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import apply, create_shipment, system_ctx

T = datetime(2031, 3, 3, 8, 0, tzinfo=UTC)
SI_AT = T + timedelta(days=5)


async def _setup(ws: Workspace, *, si_at: datetime = SI_AT) -> uuid.UUID:
    """A booked shipment (confirmed booking, so operations derive `booked`) with one SI
    cut-off, created at T."""
    with clock.frozen_at(T):
        s = await create_shipment(ws, etd=(T + timedelta(days=9)).isoformat())
        line = ShipmentLineCreate.model_validate(
            {"description": "Synthetic", "quantity": "1", "quantity_unit": "KGM"}
        )
        await apply(ws, s.id, LineAdded(line=line))
        carrier = s.customer_id  # any party will do as the carrier in a test
        await apply(
            ws,
            s.id,
            BookingRecorded(
                booking=BookingCreate.model_validate(
                    {"carrier_id": carrier, "status": "confirmed", "si_cutoff": si_at.isoformat()}
                )
            ),
        )
    return s.id


def _cutoff_only() -> TimerHandlerRegistry:
    """Only the cut-off reminder kind: the follow-ups the handler also starts (ADR 0054) schedule
    timers of their own, which these tests don't count."""
    registry = TimerHandlerRegistry()
    handler = default_registry().get(TimerKind.CUTOFF_REMINDER.value)
    assert handler is not None
    registry.register(TimerKind.CUTOFF_REMINDER.value, handler)
    return registry


async def _fire(ws: Workspace, at: datetime) -> FireReport:
    with clock.frozen_at(at):
        return await TimerDispatchService(ws.sessions, _cutoff_only()).fire_due(
            system_ctx(ws), now=at
        )


async def _reminder_tasks(ws: Workspace, sid: uuid.UUID) -> list[tuple[str, str]]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            text(
                "SELECT title, dedupe_key FROM tasks WHERE shipment_id = :id AND source = 'timer'"
                " ORDER BY created_at, title"
            ),
            {"id": sid},
        )
        return [(r[0], r[1]) for r in rows]


async def _timers(ws: Workspace, sid: uuid.UUID) -> list[tuple[datetime, str]]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            text(
                "SELECT due_at, status FROM timers WHERE subject_id = :id"
                " AND kind = 'shipment.cutoff_reminder' ORDER BY due_at"
            ),
            {"id": sid},
        )
        return [(r[0], r[1]) for r in rows]


async def _follow_ups(ws: Workspace) -> list[str]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return sorted((await s.execute(text("SELECT kind FROM follow_ups"))).scalars())


async def test_follow_ups_off_keeps_the_reminder_task_but_starts_no_chase(ws: Workspace) -> None:
    """ADR 0080: the reminder task is deterministic and always lands; the forwarder chase
    (Follow-ups) starts only while the feature is on, and nothing is back-filled."""
    sid = await _setup(ws)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.FOLLOW_UPS)
    assert (await _fire(ws, SI_AT - timedelta(hours=48))).fired == 1
    assert len(await _reminder_tasks(ws, sid)) == 1
    assert await _follow_ups(ws) == []  # neither the cut-off chase nor missing documents

    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(text("UPDATE ai_feature_settings SET enabled = true"))
    assert (await _fire(ws, SI_AT - timedelta(hours=24))).fired == 1
    assert len(await _reminder_tasks(ws, sid)) == 2
    assert (await _follow_ups(ws)).count("cutoff") == 1  # this reminder's chase only


async def test_reminders_fire_at_exactly_t48_t24_t6_and_never_twice(ws: Workspace) -> None:
    sid = await _setup(ws)
    assert [d for d, st in await _timers(ws, sid) if st == "pending"] == [
        SI_AT - timedelta(hours=48),
        SI_AT - timedelta(hours=24),
        SI_AT - timedelta(hours=6),
    ]
    one_second = timedelta(seconds=1)
    for hours in (48, 24, 6):
        due = SI_AT - timedelta(hours=hours)
        assert (await _fire(ws, due - one_second)).fired == 0
        assert (await _fire(ws, due)).fired == 1
        assert (await _fire(ws, due)).fired == 0  # never twice
        assert (await _fire(ws, due + timedelta(minutes=5))).fired == 0
    assert (await _fire(ws, SI_AT + timedelta(days=1))).fired == 0

    tasks = await _reminder_tasks(ws, sid)
    titles = sorted(t for t, _ in tasks)
    assert len(tasks) == 3
    assert all(t.startswith("SI cut-off for EXP-") for t in titles)
    assert {t.rsplit(" in ", 1)[1] for t in titles} == {"48 h", "24 h", "6 h"}
    assert [st for _, st in await _timers(ws, sid)] == ["fired", "fired", "fired"]
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(
                text(
                    "SELECT count(*) FROM domain_events WHERE subject_id = :id"
                    " AND type = 'shipment.cutoff_reminder'"
                ),
                {"id": sid},
            )
        ).scalar_one()
    assert events == 3


async def test_a_moved_cutoff_reschedules_its_reminders(ws: Workspace) -> None:
    sid = await _setup(ws)
    # Fire the 48 h reminder, then the cut-off moves 12 hours later.
    assert (await _fire(ws, SI_AT - timedelta(hours=48))).fired == 1
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        booking_id = (
            await s.execute(
                text("SELECT id FROM bookings WHERE shipment_id = :id AND is_current"), {"id": sid}
            )
        ).scalar_one()
    moved = SI_AT + timedelta(hours=12)
    with clock.frozen_at(SI_AT - timedelta(hours=47)):
        await apply(ws, sid, CutoffChanged(booking_id=booking_id, cutoff=CutoffKind.SI, at=moved))
    pending = [d for d, st in await _timers(ws, sid) if st == "pending"]
    assert pending == [moved - timedelta(hours=h) for h in (48, 24, 6)]
    # New times fire; the old 24 h and 6 h times (now cancelled) pass quietly.
    assert (await _fire(ws, moved - timedelta(hours=48))).fired == 1
    assert (await _fire(ws, SI_AT - timedelta(hours=24))).fired == 0
    assert (await _fire(ws, moved - timedelta(hours=24))).fired == 1
    assert (await _fire(ws, SI_AT - timedelta(hours=6))).fired == 0
    assert (await _fire(ws, moved - timedelta(hours=6))).fired == 1
    assert len(await _reminder_tasks(ws, sid)) == 4

    # Moving it back re-arms the cancelled timers of that time without duplicates.
    with clock.frozen_at(moved - timedelta(hours=1)):
        await apply(
            ws,
            sid,
            CutoffChanged(
                booking_id=booking_id, cutoff=CutoffKind.SI, at=moved + timedelta(days=3)
            ),
        )
        await apply(
            ws,
            sid,
            CutoffChanged(
                booking_id=booking_id, cutoff=CutoffKind.SI, at=moved + timedelta(days=4)
            ),
        )
        await apply(
            ws,
            sid,
            CutoffChanged(
                booking_id=booking_id, cutoff=CutoffKind.SI, at=moved + timedelta(days=3)
            ),
        )
    statuses = [st for d, st in await _timers(ws, sid) if d > moved]
    assert statuses.count("pending") == 3


async def test_cancelling_the_shipment_cancels_its_reminders(ws: Workspace) -> None:
    sid = await _setup(ws)
    with clock.frozen_at(T + timedelta(hours=1)):
        await apply(
            ws, sid, TransitionRequested(track=Track.SHIPMENT, to="cancelled", reason="Synthetic")
        )
    assert {st for _, st in await _timers(ws, sid)} == {TimerStatus.CANCELLED.value}
    for hours in (48, 24, 6):
        assert (await _fire(ws, SI_AT - timedelta(hours=hours))).fired == 0
    assert await _reminder_tasks(ws, sid) == []


async def test_a_done_cutoff_gets_no_more_reminders(ws: Workspace) -> None:
    sid = await _setup(ws)
    with clock.frozen_at(T + timedelta(hours=2)):
        await apply(
            ws,
            sid,
            MilestoneRecorded(
                milestone=MilestoneRecord(code=MilestoneCode.SI_SUBMITTED, actual_at=T)
            ),
        )
    assert {st for _, st in await _timers(ws, sid)} == {TimerStatus.CANCELLED.value}


async def test_stale_reminders_are_ignored(ws: Workspace) -> None:
    sid = await _setup(ws)
    with clock.frozen_at(T + timedelta(hours=1)):
        result = await apply(
            ws,
            sid,
            CutoffReminderDue(
                booking_id=uuid.uuid4(),
                cutoff=CutoffKind.SI,
                cutoff_at=SI_AT,
                hours_before=48,
                dedupe_key="stale-1",
            ),
        )
    assert not result.changed
    assert await _reminder_tasks(ws, sid) == []


async def test_scan_enqueues_one_task_per_tenant_with_due_timers(
    ws: Workspace, other_ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _setup(ws)
    # The session database holds every test's tenants; a scan takes at most
    # MAX_TENANTS_PER_SCAN of them, so lift the cap to see this one whatever ran before.
    monkeypatch.setattr(timer_dispatch_service, "MAX_TENANTS_PER_SCAN", 1_000_000)
    queue = FakeTaskQueue()
    count = await TimerDispatchService(ws.sessions).scan(queue, now=SI_AT)
    tenants = {t.ctx.tenant_id for t in queue.enqueued}
    assert ws.tenant_id in tenants
    assert other_ws.tenant_id not in tenants
    assert count == len(queue.enqueued)
    assert {t.task for t in queue.enqueued} == {FIRE_TASK}
    assert all(t.ctx.actor_type.value == "system" for t in queue.enqueued)


async def test_unhandled_and_failing_timers_stay_pending(ws: Workspace) -> None:
    subject = uuid.uuid4()
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        repo = TimerRepository(s)
        for kind in ("synthetic.unknown", "synthetic.boom", "synthetic.ok"):
            await repo.schedule(
                tenant_id=ws.tenant_id,
                kind=kind,
                subject_type="synthetic",
                subject_id=subject,
                due_at=T,
            )
    seen: list[str] = []

    async def boom(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        # Writes inside the savepoint are rolled back with it.
        await uow.timers.schedule(
            tenant_id=ctx.tenant_id,
            kind="synthetic.side_effect",
            subject_type="synthetic",
            subject_id=job.subject_id,
            due_at=T,
        )
        raise RuntimeError("synthetic failure")

    async def ok(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        seen.append(job.kind)

    registry = TimerHandlerRegistry()
    registry.register("synthetic.boom", boom)
    registry.register("synthetic.ok", ok)
    report = await TimerDispatchService(ws.sessions, registry).fire_due(system_ctx(ws), now=T)
    # Kinds without a handler are never claimed (other claimers may own them), so they stay
    # pending without counting as unhandled.
    assert report == FireReport(fired=1, failed=1, unhandled=0)
    assert seen == ["synthetic.ok"]
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        rows = dict(
            (r[0], r[1])
            for r in await s.execute(
                text("SELECT kind, status FROM timers WHERE subject_id = :id"), {"id": subject}
            )
        )
    assert rows == {
        "synthetic.unknown": "pending",
        "synthetic.boom": "pending",
        "synthetic.ok": "fired",
    }


def test_default_registry_handles_cutoff_reminders() -> None:
    # Every one of these kinds is registered; later tickets register more (their own tests
    # check theirs), so this is a lower bound, not the exact set.
    assert default_registry().kinds() >= {
        "shipment.cutoff_reminder",
        "approval.expire",
        "quotation.expire",
        "invoice.collection_check",
        "intake.commitment_check",
        "products.index",
        "follow_up.step",
        "follow_up.commitment_due",
        "follow_up.missing_documents",
        "tracking.free_time",
        "exception.follow_up",
        # Workspace deletion, retention purge and export expiry (ADR 0068).
        "workspace.purge",
        "workspace.retention_purge",
        "workspace.export_expire",
        # Company registrations about to lapse (ADR 0078).
        "registration.expiry",
        "product_certificate.expiry",
        # KYC files of parties about to lapse (ADR 0131).
        "party_kyc.expiry",
        # Record framework: task reminders, the daily digest, list-export expiry (ADRs 0075-0076).
        "task.reminder",
        "notification.digest",
        "export.expire",
        # Accepted bank bills reaching maturity (ADR 0100).
        "bank_submission.maturity",
        # Re-screening parties after a sanctions list update (ADR 0235).
        "screening.rescreen",
        # A desk case's next look (ADR 0211).
        "desk.wake",
        # Asking a buyer for feedback on a dispatched sample (ADR 0137).
        "sample.feedback_due",
        # Lots reaching their expiry date (ADR 0140).
        "lot.expiry",
        # Tally sync work from domain events (ADR 0116).
        "tally.reconcile",
        "tally.parked_result",
        # Forward contracts reaching maturity with a balance (ADR 0373).
        "fx_contract.maturity",
        # Duty-credit scrips: reminders before expiry, and the expiry (ADR 0377).
        "scrip.expiry",
        # Reminders before a claim's time bar (ADR 0378).
        "claim.time_bar",
        # Accounting sync work from domain events (ADR 0395).
        "accounting.reconcile",
        # A bank facility drawdown reaching its due date.
        "facility_drawdown_due",
    }
