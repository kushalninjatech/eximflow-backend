"""In-memory fixed-window rate limiter (tests, single-process local runs). Uses app.core.clock."""

from __future__ import annotations

from app.clients.ratelimit.base import RateDecision, RateLimiterUnavailableError
from app.core import clock


class MemoryRateLimiter:
    def __init__(self) -> None:
        self._counts: dict[tuple[str, int], int] = {}
        self.healthy = True

    async def hit(self, key: str, *, limit: int, window_s: int) -> RateDecision:
        if not self.healthy:
            raise RateLimiterUnavailableError("memory rate limiter is down")
        now = int(clock.now().timestamp())
        window = now // window_s
        count = self._counts.get((key, window), 0)
        if count >= limit:
            return RateDecision(allowed=False, retry_after_s=(window + 1) * window_s - now)
        self._counts[(key, window)] = count + 1
        return RateDecision(allowed=True)
