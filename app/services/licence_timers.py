"""Licence timers (ADR 0376): reminders before a duty-relief licence's dates, and its expiry.

Three timer kinds, one subject (`licence`), keyed `licence:<id>:<kind>:<n>`:

- `licence_import_validity`: 30 and 7 days before `import_valid_until` (while imports can still
  be made), and a check the day after;
- `licence_obligation_due`: 90, 30 and 7 days before `eo_due_on` while the obligation is open, and
  the day after it;
- `licence_closing_due`: 30 and 7 days before the closing date, when the pack states one as a
  parameter. `ReliefTerms.closing` is prose today, so `closing_due_on` is None and nothing is
  armed; the handler and the schedule are ready for the day a pack states its deadline.

A reminder creates one task for finance (assignee: none, record: the licence) and one
notification per finance member (kind `expiry_reminder`, each in the member's language and
channel preferences). The "day after" timers call `expire_if_lapsed`: a licence still `active`
with both dates behind it and the obligation open becomes `expired`, with an event, a task and a
notification.

Idempotent: a timer carries the date it was armed for; a timer whose date no longer matches the
licence (the date moved) or whose licence moved on does nothing, and the task and notifications
carry a key with the date, so a redelivered timer adds nothing. `sync_timers` arms exactly the
timers a licence's status and dates call for (re-arming moved dates, cancelling the rest) and is
called by every write that can change them. Timers fire at local midnight in the workspace's zone.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import TYPE_CHECKING

from app.core import copy
from app.core.config import get_settings
from app.core.constants import ActorType, AuditAction, TimerStatus
from app.core.localization import copy_language
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.record_constants import (
    NOTIFICATION_EMAIL_KIND,
    NOTIFICATION_EMAIL_SUBJECT,
    NotificationKind,
)
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.models.notification import Notification
from app.models.relief import ReliefAuthorisation, ReliefStatus
from app.models.task import Task
from app.packs.base import IncentiveProgram
from app.packs.registry import get_pack
from app.repositories.identity import TenantRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.records import MemberDirectory
from app.repositories.reliability import OutboxRepository, TimerRepository
from app.repositories.relief import ReliefRepository
from app.repositories.shipment import TaskRepository
from app.services.notification_prefs import channels_for
from app.services.payments.money import fmt
from app.services.payments_support import tenant_zone
from app.services.relief_ledger import LICENCE_SUBJECT, licence_event

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("licences")

LICENCE_IMPORT_VALIDITY_TIMER = "licence_import_validity"
LICENCE_OBLIGATION_DUE_TIMER = "licence_obligation_due"
LICENCE_CLOSING_DUE_TIMER = "licence_closing_due"
LICENCE_TIMER_KINDS = (
    LICENCE_IMPORT_VALIDITY_TIMER,
    LICENCE_OBLIGATION_DUE_TIMER,
    LICENCE_CLOSING_DUE_TIMER,
)

IMPORT_REMINDER_DAYS = (30, 7)
OBLIGATION_REMINDER_DAYS = (90, 30, 7)
CLOSING_REMINDER_DAYS = (30, 7)
# The timer for the day after a date: it checks whether the licence has lapsed.
AFTER = -1

# Who is told and who acts: members who can change a licence.
FINANCE = Permission.FINANCE_WRITE

# Statuses in which each date still matters.
_IMPORT_OPEN = (ReliefStatus.ACTIVE.value, ReliefStatus.OBLIGATION_FULFILLED.value)
_CLOSING_OPEN = _IMPORT_OPEN


def closing_due_on(
    authorisation: ReliefAuthorisation, program: IncentiveProgram | None
) -> date | None:
    """The date the closing application is due, when the pack states it as a parameter. The
    packs describe it in prose (`ReliefTerms.closing`), so there is none until one does."""
    del authorisation, program
    return None


def timer_key(authorisation_id: uuid.UUID, kind: str, offset: int) -> str:
    return f"licence:{authorisation_id}:{kind.removeprefix('licence_')}:{_offset_name(offset)}"


def _offset_name(offset: int) -> str:
    return "after" if offset == AFTER else str(offset)


def local_midnight(day: date, zone: tzinfo) -> datetime:
    """00:00 on `day` in the workspace's time zone, as UTC."""
    return datetime.combine(day, time(0), tzinfo=zone).astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Slot:
    """One timer a licence calls for: its kind, offset (days before, or `AFTER`), the licence date
    it belongs to and the day it fires."""

    kind: str
    offset: int
    on: date

    @property
    def day(self) -> date:
        return (
            self.on + timedelta(days=1)
            if self.offset == AFTER
            else self.on - timedelta(days=self.offset)
        )


def wanted_slots(authorisation: ReliefAuthorisation, closing_due: date | None) -> list[Slot]:
    """The timers this licence's status and dates call for."""
    status = authorisation.status
    slots: list[Slot] = []
    if status in _IMPORT_OPEN:
        slots += [
            Slot(LICENCE_IMPORT_VALIDITY_TIMER, d, authorisation.import_valid_until)
            for d in IMPORT_REMINDER_DAYS
        ]
    if status == ReliefStatus.ACTIVE.value:
        slots.append(Slot(LICENCE_IMPORT_VALIDITY_TIMER, AFTER, authorisation.import_valid_until))
        slots += [
            Slot(LICENCE_OBLIGATION_DUE_TIMER, d, authorisation.obligation_due_on)
            for d in OBLIGATION_REMINDER_DAYS
        ]
        slots.append(Slot(LICENCE_OBLIGATION_DUE_TIMER, AFTER, authorisation.obligation_due_on))
    if status in _CLOSING_OPEN and closing_due is not None:
        slots += [Slot(LICENCE_CLOSING_DUE_TIMER, d, closing_due) for d in CLOSING_REMINDER_DAYS]
    return slots


async def sync_timers(
    timers: TimerRepository,
    authorisation: ReliefAuthorisation,
    *,
    zone: tzinfo,
    today: date,
) -> None:
    """Arm the timers the licence calls for and cancel every other pending one. Dates already
    past arm nothing. A timer that fired for an earlier date is armed again for the new one (the
    reminder belongs to the date); one that fired for the same date stays fired."""
    program = get_pack(authorisation.pack_code).incentive_program(authorisation.programme_code)
    keep: set[str] = set()
    for slot in wanted_slots(authorisation, closing_due_on(authorisation, program)):
        if slot.day < today:
            continue
        key = timer_key(authorisation.id, slot.kind, slot.offset)
        due = local_midnight(slot.day, zone)
        payload = {"date": slot.on.isoformat(), "days_before": slot.offset}
        timer = await timers.schedule(
            tenant_id=authorisation.tenant_id,
            kind=slot.kind,
            subject_type=LICENCE_SUBJECT,
            subject_id=authorisation.id,
            due_at=due,
            payload=payload,
            dedupe_key=key,
            rearm=True,
        )
        if timer.status == TimerStatus.FIRED.value and timer.payload != payload:
            timer.status = TimerStatus.PENDING.value
            timer.due_at = due
            timer.payload = payload
            timer.fired_at = None
            timer.attempts = 0
            timer.last_error = None
        keep.add(key)
    for timer in await timers.pending_for_subject(LICENCE_SUBJECT, authorisation.id):
        if timer.dedupe_key not in keep:
            timer.status = TimerStatus.CANCELLED.value
    await timers.db.flush()


# ================================================================ handlers


async def handle_licence_timer(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    relief = uow.repo(ReliefRepository)
    authorisation = await relief.get_one(job.subject_id, lock=True)
    if authorisation is None or authorisation.archived_at is not None:
        log.info("licence_timer_gone", timer_id=str(job.id))
        return
    try:
        offset = int(str(job.payload.get("days_before", "")))
    except ValueError:
        log.info("licence_timer_stale", timer_id=str(job.id))
        return
    program = get_pack(authorisation.pack_code).incentive_program(authorisation.programme_code)
    current = _date_of(authorisation, job.kind, program)
    if current is None or current.isoformat() != str(job.payload.get("date", "")):
        log.info("licence_timer_stale", timer_id=str(job.id))
        return
    tenant = await uow.repo(TenantRepository).get(ctx.tenant_id)
    today = _local_today(tenant_zone(tenant))
    if offset == AFTER:
        await expire_if_lapsed(ctx, uow, authorisation, today=today)
        return
    if not await _still_open(relief, authorisation, job.kind):
        log.info("licence_timer_closed", timer_id=str(job.id))
        return
    key = f"{job.dedupe_key or timer_key(authorisation.id, job.kind, offset)}:{current}"
    await _remind(ctx, uow, authorisation, program, job.kind, offset, current, key)


def _local_today(zone: tzinfo) -> date:
    from app.core import clock

    return clock.now().astimezone(zone).date()


def _date_of(
    authorisation: ReliefAuthorisation, kind: str, program: IncentiveProgram | None
) -> date | None:
    if kind == LICENCE_IMPORT_VALIDITY_TIMER:
        return authorisation.import_valid_until
    if kind == LICENCE_OBLIGATION_DUE_TIMER:
        return authorisation.obligation_due_on
    if kind == LICENCE_CLOSING_DUE_TIMER:
        return closing_due_on(authorisation, program)
    return None


async def _remaining(relief: ReliefRepository, authorisation: ReliefAuthorisation) -> Decimal:
    fulfilled = (await relief.fulfilled([authorisation.id])).get(authorisation.id, Decimal(0))
    return max(authorisation.eo_required_value - fulfilled, Decimal(0))


async def _still_open(relief: ReliefRepository, a: ReliefAuthorisation, kind: str) -> bool:
    if kind == LICENCE_OBLIGATION_DUE_TIMER:
        return a.status == ReliefStatus.ACTIVE.value and await _remaining(relief, a) > 0
    return a.status in _IMPORT_OPEN


async def expire_if_lapsed(
    ctx: TenantContext, uow: UnitOfWork, authorisation: ReliefAuthorisation, *, today: date
) -> bool:
    """`active` with import validity and the due date behind it and the obligation open: the
    licence becomes `expired`. Idempotent: anything else is left alone."""
    relief = uow.repo(ReliefRepository)
    if (
        authorisation.status != ReliefStatus.ACTIVE.value
        or authorisation.obligation_due_on >= today
        or authorisation.import_valid_until >= today
    ):
        return False
    remaining = await _remaining(relief, authorisation)
    if remaining <= 0:
        return False
    authorisation.status = ReliefStatus.EXPIRED.value
    authorisation.version += 1
    authorisation.updated_by = None
    await relief.flush()
    await uow.audit.record(
        ctx,
        action=AuditAction.UPDATE,
        subject_type=LICENCE_SUBJECT,
        subject_id=authorisation.id,
        summary=copy.LICENCES["expired"].format(number=authorisation.number)[:500],
        changes={"status": {"from": ReliefStatus.ACTIVE.value, "to": ReliefStatus.EXPIRED.value}},
    )
    await licence_event(
        ctx,
        uow.events,
        authorisation,
        "licence.expired",
        due_on=authorisation.obligation_due_on.isoformat(),
        actor=ActorType.SYSTEM.value,
    )
    program = get_pack(authorisation.pack_code).incentive_program(authorisation.programme_code)
    tenant = await uow.repo(TenantRepository).get(ctx.tenant_id)
    await sync_timers(uow.timers, authorisation, zone=tenant_zone(tenant), today=today)
    key = f"licence:{authorisation.id}:expired:{authorisation.obligation_due_on}"
    await _raise(
        ctx,
        uow,
        authorisation,
        program,
        group="expired",
        event_type="licence.expired",
        days=0,
        on=authorisation.obligation_due_on,
        key=key,
        remaining=remaining,
        due_at=None,
    )
    return True


async def _remind(
    ctx: TenantContext,
    uow: UnitOfWork,
    authorisation: ReliefAuthorisation,
    program: IncentiveProgram | None,
    kind: str,
    days: int,
    on: date,
    key: str,
) -> None:
    group = {
        LICENCE_IMPORT_VALIDITY_TIMER: "import",
        LICENCE_OBLIGATION_DUE_TIMER: "obligation",
        LICENCE_CLOSING_DUE_TIMER: "closing",
    }[kind]
    tenant = await uow.repo(TenantRepository).get(ctx.tenant_id)
    remaining = await _remaining(uow.repo(ReliefRepository), authorisation)
    await _raise(
        ctx,
        uow,
        authorisation,
        program,
        group=group,
        event_type="licence.date_due",
        days=days,
        on=on,
        key=key,
        remaining=remaining,
        due_at=local_midnight(on, tenant_zone(tenant)),
    )


async def _raise(
    ctx: TenantContext,
    uow: UnitOfWork,
    authorisation: ReliefAuthorisation,
    program: IncentiveProgram | None,
    *,
    group: str,
    event_type: str,
    days: int,
    on: date,
    key: str,
    remaining: Decimal,
    due_at: datetime | None,
) -> None:
    """One task for finance and one notification per finance member, once per `key`."""
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    name = _short_name(program, authorisation)
    shown = fmt(remaining, authorisation.currency)
    when = on.strftime("%d %b %Y")
    params = {
        "number": authorisation.number,
        "programme": name,
        "date": when,
        "days": days,
        "remaining": shown,
    }
    # A task for finance (the team, not a person): it lives on the licence, which only members
    # with trade or finance access can open.
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            record_type=LICENCE_SUBJECT,
            record_id=authorisation.id,
            subject_type=LICENCE_SUBJECT,
            subject_id=authorisation.id,
            title=copy.LICENCE_TIMERS[f"{group}_task"].format(**params)[:300],
            detail=copy.LICENCE_TIMERS[f"{group}_detail"].format(**params),
            status=TaskStatus.OPEN.value,
            due_at=due_at,
            source=TaskSource.TIMER.value,
            dedupe_key=key[:200],
        )
    )
    await uow.audit.record(
        ctx,
        action=AuditAction.CREATE,
        subject_type="task",
        subject_id=task.id,
        summary=task.title,
    )
    event: DomainEvent | None = None
    if event_type != "licence.expired":
        event = await uow.events.append(
            ctx,
            type=event_type,
            subject_type=LICENCE_SUBJECT,
            subject_id=authorisation.id,
            payload={
                "label": copy.LICENCE_EVENTS[event_type],
                "task_id": str(task.id),
                "number": authorisation.number,
                "programme": authorisation.programme_code,
                "status": authorisation.status,
                "date": on.isoformat(),
                "days_left": days,
                "actor": ActorType.SYSTEM.value,
            },
        )
    await _notify(
        ctx,
        uow,
        authorisation,
        event,
        group=group,
        key=key,
        record=f"{name} {authorisation.number}",
        days=days,
        on=on,
        remaining=shown,
    )


def _short_name(program: IncentiveProgram | None, authorisation: ReliefAuthorisation) -> str:
    if program is None:
        return authorisation.programme_code
    return program.name.split(" (", 1)[0].strip() or program.code


async def _notify(
    ctx: TenantContext,
    uow: UnitOfWork,
    authorisation: ReliefAuthorisation,
    event: DomainEvent | None,
    *,
    group: str,
    key: str,
    record: str,
    days: int,
    on: date,
    remaining: str,
) -> None:
    """The notification to every finance member (kind `expiry_reminder`: its text, each member's
    language and channel preferences; email through the outbox)."""
    members = await uow.repo(MemberDirectory).with_permission(FINANCE)
    if not members:
        return
    prefs = await uow.repo(NotificationPreferenceRepository).for_users([m.user_id for m in members])
    kind = NotificationKind.EXPIRY_REMINDER
    email_on = get_settings().mailer_provider != "none"
    notifications = uow.repo(NotificationRepository)
    outbox = uow.repo(OutboxRepository)
    for member in members:
        in_app, email = channels_for(prefs.get(member.user_id), kind)
        email = email and email_on
        if not (in_app or email):
            continue
        with copy_language(member.language):
            text = copy.NOTIFICATION_TEXT[kind.value]
            shown = on.strftime("%d %b %Y")
            what = copy.LICENCE_TIMERS[f"{group}_what"]
            when = copy.LICENCE_TIMERS[f"{group}_when"].format(days=days, date=on.isoformat())
            detail = copy.LICENCE_TIMERS[f"{group}_detail"].format(
                number=authorisation.number, date=shown, days=days, remaining=remaining
            )
            title = text["title"].format(record=record, what=what, when=when).strip()[:300]
            body = text["body"].format(detail=detail).strip()[:1000] or None
            footer = copy.NOTIFICATIONS["email_footer"]
        row = await notifications.add_once(
            Notification(
                tenant_id=ctx.tenant_id,
                recipient_id=member.user_id,
                kind=kind.value,
                subject_type=LICENCE_SUBJECT,
                subject_id=authorisation.id,
                title=title,
                body=body,
                source_event_id=event.id if event is not None else None,
                dedupe_key=f"{key}:{member.user_id}"[:200],
                in_app=in_app,
                emailed=email,
            )
        )
        if row is None:
            continue
        if email:
            await outbox.enqueue(
                tenant_id=ctx.tenant_id,
                kind=NOTIFICATION_EMAIL_KIND,
                payload={
                    "to": member.email,
                    "subject": title,
                    "body_text": "\n\n".join(p for p in (title, body, footer) if p),
                    "summary": title,
                    "notification_id": str(row.id),
                },
                idempotency_key=f"notification:{row.id}",
                now=row.created_at,
                subject_type=NOTIFICATION_EMAIL_SUBJECT,
                subject_id=row.id,
            )
        if in_app:
            await uow.events.append(
                ctx,
                type="notification.created",
                subject_type="notification",
                subject_id=row.id,
                payload={
                    "notification_id": str(row.id),
                    "kind": row.kind,
                    "title": row.title,
                    "record_type": LICENCE_SUBJECT,
                    "record_id": str(authorisation.id),
                    "audience_user_ids": [str(member.user_id)],
                },
            )


def register_licence_timers(registry: TimerHandlerRegistry) -> None:
    for kind in LICENCE_TIMER_KINDS:
        registry.register(kind, handle_licence_timer)
