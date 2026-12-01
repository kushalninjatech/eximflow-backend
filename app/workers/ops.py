"""Operational metrics collection (beat, every 30 s). Cell-level: counts only, no tenant rows."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from redis.asyncio import Redis

from app.clients.queue.depth import RedisQueueDepth
from app.core import clock
from app.core.config import get_settings
from app.core.constants import TaskQueueName
from app.db.session import SessionFactory, SessionMaker, system_session
from app.repositories.ops_metrics import OpsMetricsRepository
from app.services.ops_metrics_service import OpsMetricsService, OpsSnapshot
from app.workers.base import SystemTask
from app.workers.celery_app import celery_app
from app.workers.runner import run_async


async def collect(sessions: SessionMaker = SessionFactory) -> OpsSnapshot:
    @asynccontextmanager
    async def counts() -> AsyncIterator[OpsMetricsRepository]:
        async with system_session(sessions) as session:
            yield OpsMetricsRepository(session)

    broker = Redis.from_url(get_settings().celery_broker_url.get_secret_value())
    probe = RedisQueueDepth(broker)
    try:
        service = OpsMetricsService(counts, probe, [q.value for q in TaskQueueName])
        return await service.collect(clock.now())
    finally:
        await probe.close()


@celery_app.task(base=SystemTask, name="eximflow.ops.collect_metrics", ignore_result=True)
def collect_metrics() -> dict[str, object]:
    snapshot = run_async(collect())
    return {
        "queue_depth": snapshot.queue_depth,
        "outbox": snapshot.outbox,
        "timer_lag_s": snapshot.timer_lag_s,
    }
