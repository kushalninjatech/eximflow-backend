"""Redis `BudgetStore`: INCRBY + EXPIRE NX in one MULTI, so concurrent workers never lose an
increment and a counter never lives forever."""

from __future__ import annotations

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.clients.budget.base import BudgetStoreUnavailableError


class RedisBudgetStore:
    def __init__(self, client: Redis) -> None:
        self._client = client

    async def get(self, key: str) -> int:
        try:
            value = await self._client.get(key)
        except RedisError as exc:
            raise BudgetStoreUnavailableError(type(exc).__name__) from exc
        return int(value) if value is not None else 0

    async def incr(self, key: str, amount: int, ttl_s: int) -> int:
        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.incrby(key, amount)
                pipe.expire(key, ttl_s, nx=True)
                value, _ = await pipe.execute()
        except RedisError as exc:
            raise BudgetStoreUnavailableError(type(exc).__name__) from exc
        return int(value)

    async def close(self) -> None:
        return None  # the shared client is closed by app.core.redis.close_redis
