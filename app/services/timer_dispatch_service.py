"""Fires due timers (BUILD_PROMPT §3.3, ADR 0009 §6, ADR 0022).

Beat calls `scan` every `TIMER_SCAN_INTERVAL_S` (app/workers/celery_app.py): it asks the SECURITY DEFINER lookup which tenants have
due timers (tenant ids only) and enqueues one `fire_due` task per tenant. `fire_due` runs in that
tenant's RLS transaction, claims due timers with `FOR UPDATE SKIP LOCKED` (two workers never take
the same timer) and runs each timer's handler in its own savepoint.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from app.clients.queue.base import TaskQueue
from app.core.constants import ActorType
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.repositories.reliability import TimerRepository
from app.repositories.unit_of_work import UnitOfWork
from app.services.timer_handlers import TimerHandlerRegistry, TimerJob, registry

log = get_logger("timers")

FIRE_TASK = "eximflow.timers.fire_due"
MAX_TENANTS_PER_SCAN = 500
BATCH_SIZE = 100


@dataclass(frozen=True)
class FireReport:
    fired: int = 0
    failed: int = 0
    # No handler registered for the kind: left pending, never silently dropped.
    unhandled: int = 0


class TimerDispatchService:
    def __init__(self, sessions: SessionMaker, handlers: TimerHandlerRegistry = registry) -> None:
        self._sessions = sessions
        self._handlers = handlers

    async def tenants_with_due(self, *, now: datetime) -> list[uuid.UUID]:
        async with system_session(self._sessions) as s:
            return await TimerRepository(s).tenants_with_due(
                now=now, max_tenants=MAX_TENANTS_PER_SCAN
            )

    async def scan(self, queue: TaskQueue, *, now: datetime) -> int:
        """Enqueue one `fire_due` task per tenant with due timers. Returns how many."""
        tenants = await self.tenants_with_due(now=now)
        for tenant_id in tenants:
            ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
            await queue.enqueue(FIRE_TASK, ctx, {})
        return len(tenants)

    async def fire_due(
        self, ctx: TenantContext, *, now: datetime, limit: int = BATCH_SIZE
    ) -> FireReport:
        fired = failed = unhandled = 0
        async with tenant_session(ctx, self._sessions) as session:
            uow = UnitOfWork(session)
            # Only claim kinds this registry handles: other modules (approval expiry, ...) run
            # their own claimers for their kinds, and a timer must never be taken by the wrong one.
            claimed = await uow.timers.claim_due(
                now=now, limit=limit, kinds=sorted(self._handlers.kinds())
            )
            for timer in claimed:
                handler = self._handlers.get(timer.kind)
                if handler is None:
                    log.error("timer_without_handler", kind=timer.kind, timer_id=str(timer.id))
                    unhandled += 1
                    continue
                job = TimerJob(
                    id=timer.id,
                    kind=timer.kind,
                    subject_type=timer.subject_type,
                    subject_id=timer.subject_id,
                    due_at=timer.due_at,
                    payload=dict(timer.payload),
                    dedupe_key=timer.dedupe_key,
                )
                try:
                    async with uow.savepoint():
                        await handler(ctx, uow, job)
                        await uow.timers.mark_fired(timer, now=now)
                except Exception:  # one bad timer must not block the rest
                    # Stays pending; the next scan retries it.
                    log.exception("timer_handler_failed", kind=job.kind, timer_id=str(job.id))
                    failed += 1
                else:
                    fired += 1
        return FireReport(fired=fired, failed=failed, unhandled=unhandled)
