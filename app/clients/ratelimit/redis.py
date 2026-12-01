"""Redis fixed-window rate limiter: INCR + EXPIRE NX in one MULTI per window key."""

from __future__ import annotations

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.clients.ratelimit.base import RateDecision, RateLimiterUnavailableError
from app.core import clock


class RedisRateLimiter:
    def __init__(self, client: Redis, *, prefix: str) -> None:
        self._client = client
        self._prefix = prefix

    async def hit(self, key: str, *, limit: int, window_s: int) -> RateDecision:
        now = int(clock.now().timestamp())
        window = now // window_s
        redis_key = f"{self._prefix}:{key}:{window}"
        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.incr(redis_key)
                pipe.expire(redis_key, window_s * 2, nx=True)
                count, _ = await pipe.execute()
        except RedisError as exc:
            raise RateLimiterUnavailableError(type(exc).__name__) from exc
        if int(count) > limit:
            return RateDecision(allowed=False, retry_after_s=(window + 1) * window_s - now)
        return RateDecision(allowed=True)
