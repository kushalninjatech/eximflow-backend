"""The `desk.wake` timer (ADR 0211): a case's next look is due.

The handler runs in the timer dispatcher's tenant transaction, so it only decides and enqueues:
the turn itself calls a model and must not run inside a transaction. The turn task is enqueued
after the timer's transaction commits. Nothing is enqueued for a missing, paused or closed case,
or while the desk's switch is off (the wake is spent; opening, resuming or the next change asks
for a new one).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from pydantic import JsonValue

from app.ai.desks.registry import DeskRegistry, desks
from app.clients.queue.base import TaskQueue
from app.core.constants import TaskQueueName
from app.core.desk_constants import (
    DESK_TURN_TASK,
    DESK_WAKE_TIMER,
    DeskCaseStatus,
    TurnTrigger,
)
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.repositories.desk import DeskRepositories
from app.services.ai_feature_service import feature_enabled

if TYPE_CHECKING:  # timer_handlers builds its registry from this module at import
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

DeskWakeHandler = Callable[[TenantContext, "UnitOfWork", "TimerJob"], Awaitable[None]]

log = get_logger("desks.timers")


def _trigger(payload: dict[str, object]) -> TurnTrigger:
    try:
        return TurnTrigger(str(payload.get("trigger", TurnTrigger.TIMER.value)))
    except ValueError:
        return TurnTrigger.TIMER


def make_desk_wake(
    queue: Callable[[], TaskQueue], registry: DeskRegistry = desks
) -> DeskWakeHandler:
    async def handle(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        repos = uow.repo(DeskRepositories.on)
        case = await repos.cases.get(job.subject_id)
        if case is None or case.status != DeskCaseStatus.ACTIVE.value:
            return
        desk = registry.get(case.desk)
        if desk is None or not await feature_enabled(repos.features, desk.feature):
            log.info("desk_wake_skipped", case_id=str(case.id), desk=case.desk)
            return
        ref: dict[str, JsonValue] = {
            "timer_id": str(job.id),
            **{k: str(v) for k, v in job.payload.items() if k != "trigger"},
        }
        payload: dict[str, JsonValue] = {
            "case_id": str(case.id),
            "trigger": _trigger(job.payload).value,
            "trigger_ref": ref,
        }

        async def enqueue() -> None:
            await queue().enqueue(DESK_TURN_TASK, ctx, payload, queue=TaskQueueName.AI_FAST)

        repos.cases.after_commit(enqueue)

    return handle


def register_desk_timers(
    registry: TimerHandlerRegistry, queue: Callable[[], TaskQueue] | None = None
) -> None:
    if queue is None:
        from app.clients.queue.factory import get_task_queue

        queue = get_task_queue
    registry.register(DESK_WAKE_TIMER, make_desk_wake(queue))
