"""Claim time bars (ADR 0378 §3): the deadline rule and the owner's reminders.

A claim's deadlines are dates on the claim: `notice_due_on` (discovery + notice days),
`suit_due_on` (entered by a person) and, for credit insurance, `due_date`. While the claim is open
(a rejected claim we filed still counts: it can be disputed) its time bar is the nearest of them.

The owner is reminded 7 days and 1 day before the time bar, once each: a timer per reminder whose
dedupe key names the deadline date (`claim:<id>:time_bar_<n>d:<date>`), so a re-delivered timer
adds nothing and a moved deadline arms fresh reminders while the stale ones are cancelled. The
handler raises a task on the claim for its owner and an event (no amounts).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING

from app.core import copy
from app.core.claim_constants import (
    CLAIM_SUBJECT,
    CLAIM_TIME_BAR_TIMER,
    REMINDER_DAYS,
    ClaimDirection,
    ClaimKind,
    ClaimStatus,
    time_bar_timer_key,
)
from app.core.constants import ActorType, AuditAction, TimerStatus
from app.core.logging import get_logger
from app.core.shipment_constants import TaskSource, TaskStatus
from app.models.claim import Claim
from app.models.task import Task
from app.repositories.claim import ClaimRepository
from app.repositories.reliability import TimerRepository
from app.repositories.shipment import TaskRepository

if TYPE_CHECKING:
    import uuid

    from app.core.tenancy import TenantContext
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("claims")


# ================================================================ the rule (pure)


def deadlines_open(status: str, direction: str) -> bool:
    """Settled and withdrawn claims are done; a rejected claim is done unless we filed it."""
    if status in (ClaimStatus.SETTLED, ClaimStatus.WITHDRAWN):
        return False
    if status == ClaimStatus.REJECTED:
        return direction == ClaimDirection.FILED
    return True


def time_bar(
    *,
    status: str,
    direction: str,
    kind: str,
    notice_due_on: date | None,
    suit_due_on: date | None,
    due_date: date | None,
) -> date | None:
    """The nearest open deadline, or None."""
    if not deadlines_open(status, direction):
        return None
    candidates = [notice_due_on, suit_due_on]
    if kind == ClaimKind.CREDIT_INSURANCE:
        candidates.append(due_date)
    dates = [d for d in candidates if d is not None]
    return min(dates) if dates else None


def time_bar_of(claim: Claim) -> date | None:
    if claim.archived_at is not None:
        return None
    return time_bar(
        status=claim.status,
        direction=claim.direction,
        kind=claim.kind,
        notice_due_on=claim.notice_due_on,
        suit_due_on=claim.suit_due_on,
        due_date=claim.due_date,
    )


def notice_due(discovered_on: date | None, notice_days: int) -> date | None:
    return None if discovered_on is None else discovered_on + timedelta(days=notice_days)


@dataclass(frozen=True)
class Reminder:
    days: int
    due_at: datetime
    key: str


def reminders(
    claim_id: uuid.UUID, bar: date | None, today: date, days: Sequence[int] = REMINDER_DAYS
) -> list[Reminder]:
    """The reminders still ahead: `n` days before the time bar, at the start of that day (UTC).
    One whose day has passed is not armed (the later one still is)."""
    if bar is None:
        return []
    out = []
    for n in days:
        day = bar - timedelta(days=n)
        if day >= today:
            out.append(
                Reminder(
                    n,
                    datetime.combine(day, time(0), tzinfo=UTC),
                    time_bar_timer_key(claim_id, n, bar),
                )
            )
    return out


# ================================================================ arming


async def sync_reminders(timers: TimerRepository, claim: Claim, *, today: date) -> None:
    """Arm the reminders for the claim's current time bar and cancel any other pending one."""
    bar = time_bar_of(claim)
    wanted = reminders(claim.id, bar, today)
    stamp = bar.isoformat() if bar is not None else None
    keys = {r.key for r in wanted}
    for timer in await timers.pending_for_subject(CLAIM_SUBJECT, claim.id):
        if timer.kind == CLAIM_TIME_BAR_TIMER and timer.dedupe_key not in keys:
            timer.status = TimerStatus.CANCELLED.value
    await timers.flush()
    for r in wanted:
        await timers.schedule(
            tenant_id=claim.tenant_id,
            kind=CLAIM_TIME_BAR_TIMER,
            subject_type=CLAIM_SUBJECT,
            subject_id=claim.id,
            due_at=r.due_at,
            payload={"time_bar": stamp, "days": r.days},
            dedupe_key=r.key,
            rearm=True,
        )


# ================================================================ firing


async def handle_claim_time_bar(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """A task on the claim for its owner. Idempotent: the task carries the timer's dedupe key. A
    stale reminder (the claim closed, was archived or its time bar moved) does nothing."""
    claim = await uow.repo(ClaimRepository).get_one(job.subject_id)
    expected = str(job.payload.get("time_bar", ""))
    bar = time_bar_of(claim) if claim is not None else None
    if claim is None or bar is None or bar.isoformat() != expected:
        log.info("claim_time_bar_stale", timer_id=str(job.id))
        return
    days = int(job.payload.get("days", 0))
    key = job.dedupe_key or time_bar_timer_key(claim.id, days, bar)
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    left = copy.CLAIMS["day"] if days == 1 else copy.CLAIMS["days"].format(n=days)
    when = bar.strftime("%d %b %Y")
    title = copy.CLAIMS["time_bar_task"].format(ref=claim.ref, date=when, days=left)
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            # The task lives on the claim (its page shows it, ADR 0075), for its owner.
            record_type=CLAIM_SUBJECT,
            record_id=claim.id,
            subject_type=CLAIM_SUBJECT,
            subject_id=claim.id,
            title=title[:300],
            detail=copy.CLAIMS["time_bar_detail"].format(
                ref=claim.ref, counterparty=claim.counterparty_name, date=when
            ),
            assignee_user_id=claim.owner_id,
            status=TaskStatus.OPEN.value,
            due_at=datetime.combine(bar, time(0), tzinfo=UTC),
            source=TaskSource.TIMER.value,
            dedupe_key=key,
        )
    )
    await uow.audit.record(
        ctx,
        action=AuditAction.CREATE,
        subject_type="task",
        subject_id=task.id,
        summary=title[:500],
    )
    await uow.events.append(
        ctx,
        type="claim.time_bar_reminder",
        subject_type=CLAIM_SUBJECT,
        subject_id=claim.id,
        payload={
            "label": copy.CLAIM_EVENTS["claim.time_bar_reminder"],
            "ref": claim.ref,
            "status": claim.status,
            "time_bar": bar.isoformat(),
            "days_before": days,
            "task_id": str(task.id),
            "actor": ActorType.SYSTEM.value,
        },
    )


def register_claim_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(CLAIM_TIME_BAR_TIMER, handle_claim_time_bar)
