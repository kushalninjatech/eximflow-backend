"""Billing timers (ticket #187, ADR 0435): the trial end, the period end and the end of a past-due
subscription's grace days. Each handler re-reads the subscription under its row lock through
`SubscriptionService` and does nothing when the state already moved, so a redelivered or stale
timer changes nothing."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.services.billing.subscriptions import (
    GRACE_END_TIMER,
    PERIOD_END_TIMER,
    TRIAL_END_TIMER,
    SubscriptionService,
)

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("billing")

Step = Callable[[SubscriptionService], Awaitable[bool]]


def _handler(
    step: Step,
) -> Callable[[TenantContext, UnitOfWork, TimerJob], Awaitable[None]]:
    async def handle(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        service = uow.repo(lambda session: SubscriptionService.on(ctx, session))
        if not await step(service):
            log.info("billing_timer_stale", kind=job.kind, timer_id=str(job.id))

    return handle


handle_trial_end = _handler(SubscriptionService.on_trial_end)
handle_period_end = _handler(SubscriptionService.on_period_end)
handle_grace_end = _handler(SubscriptionService.on_grace_end)


def register_billing_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(TRIAL_END_TIMER, handle_trial_end)
    registry.register(PERIOD_END_TIMER, handle_period_end)
    registry.register(GRACE_END_TIMER, handle_grace_end)
