"""The "done for you" digest of what automations did on their own (ADR 0210 §5.3, ADR 0459 part 2c).

A timer of kind `autonomy.digest`, not a beat task: the first automatic action after a slot
schedules one timer for the next slot (the dedupe key shares it between all actions of that slot),
so a workspace that does nothing on its own never gets one and nothing scans across tenants. When
the timer fires, the automatic approvals of its window `(since, due_at]` become one
`autonomy.digest_ready` event; the notification rule tells owners and admins.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.tenancy import TenantContext
from app.models.ai_workspace_settings import DEFAULT_DIGEST
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository
from app.repositories.autonomy_digest import (
    DIGEST_EVENT,
    DIGEST_SUBJECT,
    AutonomyDigestRepository,
)

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

DIGEST_TIMER = "autonomy.digest"
DIGEST_MAX_ITEMS = 50
# How many summaries the notification body quotes.
DIGEST_BODY_LINES = 5
OFF = "off"
# Local wall-clock hours of each schedule's slots; `weekly` is on Fridays only.
_HOURS: dict[str, tuple[int, ...]] = {"daily": (18,), "twice_daily": (12, 18), "weekly": (18,)}
_FRIDAY = 4
# A weekly slot is at most 7 days away; one more day of margin around a DST change.
_SPAN_DAYS = 8


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _slots_on(day: datetime, schedule: str, zone: ZoneInfo) -> list[datetime]:
    """The slots of one local calendar day (UTC), oldest first. Wall times are built in the zone
    and then converted, so a day with a DST change keeps 12:00 and 18:00 local."""
    if schedule == "weekly" and day.weekday() != _FRIDAY:
        return []
    return [
        datetime.combine(day.date(), time(hour), tzinfo=zone).astimezone(UTC)
        for hour in _HOURS[schedule]
    ]


def _slots_around(moment: datetime, schedule: str, zone: ZoneInfo) -> list[datetime]:
    local = moment.astimezone(zone)
    slots: list[datetime] = []
    for offset in range(-_SPAN_DAYS, _SPAN_DAYS + 1):
        slots.extend(_slots_on(local + timedelta(days=offset), schedule, zone))
    return sorted(slots)


def next_slot(now: datetime, schedule: str, zone: ZoneInfo) -> datetime:
    """The first slot strictly after `now` (UTC): a time exactly on a slot moves to the next."""
    return next(s for s in _slots_around(now, schedule, zone) if s > now)


def previous_slot(slot: datetime, schedule: str, zone: ZoneInfo) -> datetime:
    """The slot before `slot` under the same schedule: the inverse of `next_slot`."""
    return max(s for s in _slots_around(slot, schedule, zone) if s < slot)


async def schedule_digest(
    ctx: TenantContext,
    digests: AutonomyDigestRepository,
    tenant_tz: str | None,
    now: datetime,
    schedule: str | None,
) -> None:
    """Make sure a digest timer waits for the next slot. `schedule` is the workspace's setting
    (None: no row yet, so the default). Off schedules nothing; a slot's timer is shared and keeps
    the `since` it was first scheduled with."""
    schedule = schedule or DEFAULT_DIGEST
    if schedule == OFF or schedule not in _HOURS:
        return
    zone = _zone(tenant_tz)
    slot = next_slot(now, schedule, zone)
    await digests.schedule_once(
        tenant_id=ctx.tenant_id,
        kind=DIGEST_TIMER,
        due_at=slot,
        since=previous_slot(slot, schedule, zone),
        dedupe_key=f"{DIGEST_TIMER}:{ctx.tenant_id}:{int(slot.timestamp())}",
    )


def digest_line(count: int) -> str:
    key = "line_one" if count == 1 else "line"
    return copy.AUTONOMY_DIGEST[key].format(count=count)


async def handle_autonomy_digest(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Write the digest event for the timer's window. Nothing when the setting is now off or the
    window is empty. Idempotent: a slot that already has its event gets no second one, and the
    notification rule's key (per slot) would keep it to one notification anyway."""
    row = await uow.repo(AIWorkspaceSettingsRepository).current()
    schedule = row.digest if row is not None else DEFAULT_DIGEST
    if schedule == OFF:
        return
    until = job.due_at
    try:
        since = datetime.fromisoformat(str(job.payload["since"]))
    except (KeyError, ValueError):
        # A timer without its window (`schedule_digest` always writes it): one slot back.
        tenant = await uow.approvals.tenants.get(ctx.tenant_id)
        zone = _zone(tenant.timezone if tenant is not None else None)
        since = previous_slot(until, schedule if schedule in _HOURS else DEFAULT_DIGEST, zone)
    digests = uow.repo(AutonomyDigestRepository)
    if await digests.already_written(ctx.tenant_id, until):
        return
    total, items = await digests.window(since, until, limit=DIGEST_MAX_ITEMS, now=clock.now())
    if total == 0:
        return
    await uow.events.append(
        ctx,
        type=DIGEST_EVENT,
        subject_type=DIGEST_SUBJECT,
        subject_id=ctx.tenant_id,
        payload={
            "since": since.isoformat(),
            "until": until.isoformat(),
            "schedule": schedule,
            "count": total,
            "items": items,
            "line": digest_line(total),
        },
    )


def register_autonomy_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(DIGEST_TIMER, handle_autonomy_digest)
