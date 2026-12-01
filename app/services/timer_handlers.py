"""Timer handlers by kind (ADR 0022). The dispatcher claims due timers and calls the handler
registered for each timer's kind inside the tenant's transaction.

A handler must be idempotent: a timer can be delivered again after a crash between the handler's
work and the commit (at-least-once).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.core.shipment_constants import CutoffKind, TimerKind
from app.core.tenancy import TenantContext
from app.core.tracking_constants import TrackingTimerKind
from app.repositories.unit_of_work import UnitOfWork
from app.services.approval_service import ApprovalService
from app.services.exception_planner_service import ExceptionPlannerService
from app.services.recovery_wording import TemplateRecoveryWriter
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import CutoffReminderDue
from app.services.tracking_service import TrackingService

log = get_logger("timers")


@dataclass(frozen=True)
class TimerJob:
    """What a handler gets: a copy of the timer row, never the row itself."""

    id: uuid.UUID
    kind: str
    subject_type: str
    subject_id: uuid.UUID
    due_at: datetime
    payload: dict[str, Any] = field(default_factory=dict)
    dedupe_key: str | None = None


TimerHandler = Callable[[TenantContext, UnitOfWork, TimerJob], Awaitable[None]]


class TimerHandlerRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, TimerHandler] = {}

    def register(self, kind: str, handler: TimerHandler) -> None:
        if kind in self._handlers:
            raise ValueError(f"a handler for {kind!r} is already registered")
        self._handlers[kind] = handler

    def get(self, kind: str) -> TimerHandler | None:
        return self._handlers.get(kind)

    def kinds(self) -> frozenset[str]:
        return frozenset(self._handlers)


async def handle_cutoff_reminder(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Ask the coordinator to create the reminder task (it drops stale reminders)."""
    if job.dedupe_key is None:  # pragma: no cover - the coordinator always sets one
        log.warning("cutoff_reminder_without_key", timer_id=str(job.id))
        return
    proposal = CutoffReminderDue(
        booking_id=uuid.UUID(str(job.payload["booking_id"])),
        cutoff=CutoffKind(job.payload["cutoff"]),
        cutoff_at=datetime.fromisoformat(str(job.payload["cutoff_at"])),
        hours_before=int(job.payload["hours_before"]),
        dedupe_key=job.dedupe_key,
    )
    try:
        await ShipmentCoordinator(ctx, uow.shipments).apply(job.subject_id, proposal)
    except NotFoundError:
        log.info("cutoff_reminder_shipment_gone", timer_id=str(job.id))


async def handle_free_time(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Free time at destination is about to end (or ended): task + alert, unless the plan moved
    on (container picked up, new last free day) and this timer is stale (ADR 0056)."""
    if job.dedupe_key is None:  # pragma: no cover - always planned with a key
        return
    unit = uow.tracking
    service = TrackingService(ctx, unit.tracking, unit.shipments)
    await service.free_time_due(job.subject_id, dedupe_key=job.dedupe_key)


async def handle_exception_follow_up(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Check back on a chosen recovery option (ADR 0057)."""
    if job.dedupe_key is None or "exception_id" not in job.payload:  # pragma: no cover
        return
    unit = uow.tracking
    planner = ExceptionPlannerService(
        ctx,
        unit,
        approvals=ApprovalService(ctx, unit.approvals),
        writer=TemplateRecoveryWriter(),
    )
    await planner.follow_up_due(
        job.subject_id,
        exception_id=uuid.UUID(str(job.payload["exception_id"])),
        key=job.dedupe_key,
    )


def default_registry() -> TimerHandlerRegistry:
    registry = TimerHandlerRegistry()
    registry.register(TimerKind.CUTOFF_REMINDER.value, handle_cutoff_reminder)
    registry.register(TrackingTimerKind.FREE_TIME.value, handle_free_time)
    registry.register(TrackingTimerKind.EXCEPTION_FOLLOW_UP.value, handle_exception_follow_up)
    return registry


registry = default_registry()
