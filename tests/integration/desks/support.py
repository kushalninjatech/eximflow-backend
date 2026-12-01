"""Helpers for desk integration tests: read cases, turns and tasks back; fire wakes; run the
turn tasks the wake handler enqueued."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select

from app.ai.desks.runner import DeskTurnRunner
from app.ai.desks.runtime import TurnOutcome
from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.core.constants import ActorType
from app.core.desk_constants import DESK_TURN_TASK, TurnTrigger
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.desk import DeskCase, DeskTurn
from app.models.outbox import Timer
from app.models.task import Task
from app.services.timer_dispatch_service import FireReport, TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry
from tests.integration.conftest import Workspace


def system(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def case_of(ws: Workspace, shipment_id: uuid.UUID) -> DeskCase | None:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(DeskCase).where(DeskCase.subject_id == shipment_id)
        return (await s.execute(stmt)).scalar_one_or_none()


async def turns_of(ws: Workspace, case_id: uuid.UUID) -> list[DeskTurn]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(DeskTurn).where(DeskTurn.case_id == case_id).order_by(DeskTurn.seq)
        return list((await s.execute(stmt)).scalars())


async def ai_tasks(ws: Workspace, shipment_id: uuid.UUID) -> list[Task]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = (
            select(Task)
            .where(Task.shipment_id == shipment_id, Task.source == "ai")
            .order_by(Task.created_at, Task.id)
        )
        return list((await s.execute(stmt)).scalars())


async def wakes(ws: Workspace, case_id: uuid.UUID, *, status: str = "pending") -> list[Timer]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = (
            select(Timer)
            .where(Timer.kind == "desk.wake", Timer.subject_id == case_id, Timer.status == status)
            .order_by(Timer.due_at)
        )
        return list((await s.execute(stmt)).scalars())


async def fire_wakes(
    ws: Workspace, timers: TimerHandlerRegistry, *, at: datetime | None = None
) -> FireReport:
    """Fire every due wake as if the coalescing window had passed."""
    now = at or clock.now() + timedelta(minutes=2)
    return await TimerDispatchService(ws.sessions, handlers=timers).fire_due(system(ws), now=now)


async def run_enqueued(queue: FakeTaskQueue, runner: DeskTurnRunner) -> list[TurnOutcome]:
    """Run the turn tasks the wake handler enqueued (what the Celery worker would do)."""
    outcomes: list[TurnOutcome] = []
    pending, queue.enqueued[:] = list(queue.enqueued), []
    for task in pending:
        assert task.task == DESK_TURN_TASK
        payload = task.payload
        ref = payload.get("trigger_ref")
        outcomes += await runner.run(
            task.ctx,
            uuid.UUID(str(payload["case_id"])),
            trigger=TurnTrigger(str(payload["trigger"])),
            trigger_ref=ref if isinstance(ref, dict) else None,
        )
    return outcomes
