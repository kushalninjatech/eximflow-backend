"""The Redis lock store against real Redis (ADR 0211): one holder, token-checked release, TTL,
flags, and two turn runners racing for one case."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Any

import pytest
from redis.asyncio import Redis

from app.ai.desks.runner import DeskTurnRunner
from app.ai.desks.runtime import TurnOutcome
from app.clients.locks.redis import RedisLockStore
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.desk_constants import TurnStatus, TurnTrigger
from app.core.tenancy import TenantContext


@pytest.fixture
async def store(stack_settings: Settings) -> AsyncIterator[RedisLockStore]:
    client = Redis.from_url(stack_settings.redis_url.get_secret_value())
    try:
        yield RedisLockStore(client)
    finally:
        await client.aclose()


async def test_one_holder_and_release_by_token_only(store: RedisLockStore) -> None:
    key = f"test:lock:{uuid.uuid4()}"
    token = await store.acquire(key, 30)
    assert token is not None
    assert await store.acquire(key, 30) is None
    assert await store.release(key, "not-the-token") is False
    assert await store.acquire(key, 30) is None
    assert await store.release(key, token) is True
    assert await store.acquire(key, 30) is not None


async def test_a_lock_expires(store: RedisLockStore) -> None:
    key = f"test:lock:{uuid.uuid4()}"
    assert await store.acquire(key, 1) is not None
    await asyncio.sleep(1.2)
    assert await store.acquire(key, 1) is not None


async def test_flags(store: RedisLockStore) -> None:
    key = f"test:flag:{uuid.uuid4()}"
    assert await store.take_flag(key) is False
    await store.set_flag(key, 30)
    assert await store.take_flag(key) is True
    assert await store.take_flag(key) is False


class SlowRuntime:
    """A turn that takes a moment, so a second trigger arrives while it runs."""

    def __init__(self) -> None:
        self.running = 0
        self.max_running = 0
        self.turns = 0

    async def run_turn(
        self,
        ctx: TenantContext,
        case_id: uuid.UUID,
        *,
        trigger: TurnTrigger,
        trigger_ref: Mapping[str, Any] | None = None,
    ) -> TurnOutcome:
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        await asyncio.sleep(0.3)
        self.running -= 1
        self.turns += 1
        return TurnOutcome(case_id, uuid.uuid4(), TurnStatus.COMPLETED)

    async def request_wake(self, *args: Any, **kwargs: Any) -> None:
        return None


async def test_two_runners_never_run_one_case_at_once(store: RedisLockStore) -> None:
    runtime = SlowRuntime()
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    case = uuid.uuid4()
    first = DeskTurnRunner(runtime, store)  # type: ignore[arg-type]
    second = DeskTurnRunner(runtime, store)  # type: ignore[arg-type]

    async def late() -> list[TurnOutcome]:
        await asyncio.sleep(0.1)
        return await second.run(ctx, case, trigger=TurnTrigger.EVENT)

    a, b = await asyncio.gather(first.run(ctx, case, trigger=TurnTrigger.TIMER), late())
    assert runtime.max_running == 1
    # The second trigger only flagged a re-run; the first runner ran it.
    assert (len(a), len(b)) == (2, 0)
    assert runtime.turns == 2
