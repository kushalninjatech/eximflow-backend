"""Ops metrics sources (ADR 0066): cell-wide counts through the scheduler-owned functions, and
Celery queue depth on a real Redis."""

from __future__ import annotations

import uuid
from datetime import timedelta

from redis.asyncio import Redis

from app.clients.queue.depth import PRIORITY_SEP, RedisQueueDepth
from app.core import clock
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.repositories.ops_metrics import OpsMetricsRepository
from app.repositories.reliability import OutboxRepository, TimerRepository
from tests.integration.conftest import Workspace


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def test_counts_span_tenants_without_reading_rows(ws: Workspace, other_ws: Workspace) -> None:
    now = clock.now()
    async with system_session(ws.sessions) as s:
        before = await OpsMetricsRepository(s).outbox_status_counts()
    for w in (ws, other_ws):
        async with tenant_session(_ctx(w), w.sessions) as s:
            await OutboxRepository(s).enqueue(
                tenant_id=w.tenant_id,
                kind="test.ops",
                payload={},
                idempotency_key=f"ops-{uuid.uuid4()}",
                now=now,
            )
            await TimerRepository(s).schedule(
                tenant_id=w.tenant_id,
                kind="test.ops_lag",
                subject_type="test",
                subject_id=uuid.uuid4(),
                due_at=now - timedelta(minutes=10),
            )
    async with system_session(ws.sessions) as s:
        repo = OpsMetricsRepository(s)
        after = await repo.outbox_status_counts()
        lag = await repo.timer_lag_seconds(now)
    assert after.get("pending", 0) - before.get("pending", 0) == 2
    assert lag >= 600


async def test_lag_is_zero_when_nothing_is_due(ws: Workspace) -> None:
    async with system_session(ws.sessions) as s:
        lag = await OpsMetricsRepository(s).timer_lag_seconds(clock.now() - timedelta(days=3650))
    assert lag == 0.0


async def test_queue_depth_sums_priority_lists(stack_settings: Settings) -> None:
    client = Redis.from_url(stack_settings.redis_url.get_secret_value())
    queue = f"q{uuid.uuid4().hex[:8]}"
    try:
        await client.rpush(queue, "a", "b")
        await client.rpush(f"{queue}{PRIORITY_SEP}6", "c")
        probe = RedisQueueDepth(client)
        assert await probe.depths([queue, "empty-queue"]) == {queue: 3, "empty-queue": 0}
    finally:
        await client.delete(queue, f"{queue}{PRIORITY_SEP}6")
        await client.aclose()
