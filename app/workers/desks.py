"""`ai_fast` queue: one desk case's turn(s) (ADR 0211).

Enqueued by the `desk.wake` timer after its transaction commits. Single-flight per case through
the lock store; a lock store that can't be reached retries the task later (never runs unlocked).
"""

from __future__ import annotations

import uuid
from contextlib import AbstractAsyncContextManager
from typing import Any

from app.ai.desks.registry import desks
from app.ai.desks.runner import DeskTurnRunner
from app.ai.desks.runtime import DeskRuntime, TurnOutcome
from app.ai.desks.selection import ModelDeskSelector
from app.ai.router.factory import build_model_router
from app.clients.locks.base import LockStoreUnavailableError
from app.clients.locks.factory import get_lock_store
from app.clients.queue.factory import get_task_queue
from app.core import tenancy
from app.core.desk_constants import DESK_TURN_TASK, TurnTrigger
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService
from app.workers.base import TenantTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async

log = get_logger("worker.desks")

LOCK_RETRY_S = 60


def build_runner(sessions: SessionMaker = SessionFactory) -> DeskTurnRunner:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    runtime = DeskRuntime(
        sessions,
        registry=desks,
        selector=ModelDeskSelector(build_model_router(AIRunService(scope))),
        queue=get_task_queue(),
    )
    return DeskTurnRunner(runtime, get_lock_store())


async def run_desk_turn_body(
    runner: DeskTurnRunner,
    case_id: str,
    trigger: str,
    trigger_ref: dict[str, Any] | None,
) -> list[TurnOutcome]:
    try:
        parsed = TurnTrigger(trigger)
    except ValueError:
        parsed = TurnTrigger.TIMER
    ref = {str(k): str(v) for k, v in (trigger_ref or {}).items()}
    return await runner.run(tenancy.current(), uuid.UUID(case_id), trigger=parsed, trigger_ref=ref)


@celery_app.task(base=TenantTask, bind=True, name=DESK_TURN_TASK, max_retries=10)
def run_desk_turn(  # type: ignore[no-untyped-def]
    self,
    case_id: str,
    trigger: str = TurnTrigger.TIMER.value,
    trigger_ref: dict[str, Any] | None = None,
) -> dict[str, object]:
    try:
        outcomes = run_async(run_desk_turn_body(build_runner(), case_id, trigger, trigger_ref))
    except LockStoreUnavailableError:
        log.warning("desk_turn_lock_store_down", case_id=case_id)
        raise self.retry(countdown=LOCK_RETRY_S) from None
    return {
        "turns": [
            {
                "turn_id": str(o.turn_id) if o.turn_id else None,
                "status": o.status.value if o.status else None,
                "reason": o.reason,
            }
            for o in outcomes
        ]
    }
