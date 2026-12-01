"""RedisBudgetStore + BudgetGuard against a real Redis."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from redis.asyncio import Redis

from app.ai.router.budget import BudgetGuard
from app.clients.budget.base import BudgetStoreUnavailableError
from app.clients.budget.redis import RedisBudgetStore
from app.core.config import Settings


@pytest.fixture
async def redis(stack_settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(stack_settings.redis_url.get_secret_value())
    yield client
    await client.aclose()


async def test_incr_sets_ttl_once_and_counts(redis: Redis) -> None:
    store = RedisBudgetStore(redis)
    key = f"test:{uuid.uuid4()}"
    assert await store.get(key) == 0
    assert await store.incr(key, 5, 100) == 5
    ttl = await redis.ttl(key)
    assert 0 < ttl <= 100
    assert await store.incr(key, 7, 5) == 12
    assert await redis.ttl(key) >= ttl - 1  # NX: the first TTL stays
    assert await store.get(key) == 12


async def test_guard_tracks_spend_in_redis(redis: Redis) -> None:
    guard = BudgetGuard(
        RedisBudgetStore(redis), daily_budget_usd=Decimal("1"), requests_per_minute=2
    )
    tenant = uuid.uuid4()
    await guard.record_spend(tenant, Decimal("0.12345678"))
    await guard.record_spend(tenant, Decimal("0.00000001"))
    assert await guard.spent_today(tenant) == Decimal("0.12345679")
    assert [await guard.acquire_rate(tenant) for _ in range(3)] == [True, True, False]


async def test_unreachable_redis_raises_store_unavailable() -> None:
    client = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    store = RedisBudgetStore(client)
    try:
        with pytest.raises(BudgetStoreUnavailableError):
            await store.get("k")
        with pytest.raises(BudgetStoreUnavailableError):
            await store.incr("k", 1, 10)
    finally:
        await client.aclose()
