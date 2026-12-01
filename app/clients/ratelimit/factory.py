"""Rate limiter factory — `RATE_LIMITER=redis | memory` (memory: development/test only)."""

from __future__ import annotations

from functools import lru_cache

from app.clients.ratelimit.base import RateLimiter
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_rate_limiter(settings: Settings) -> RateLimiter:
    match settings.rate_limiter:
        case "redis":
            from app.clients.ratelimit.redis import RedisRateLimiter
            from app.core.redis import get_redis

            return RedisRateLimiter(get_redis(), prefix=f"ratelimit:{settings.cell_id}")
        case "memory" if settings.allows_fakes:
            from app.clients.ratelimit.fake import MemoryRateLimiter

            return MemoryRateLimiter()
    raise ConfigError(f"Unsupported rate limiter: {settings.rate_limiter!r}")


@lru_cache
def get_rate_limiter() -> RateLimiter:
    return build_rate_limiter(get_settings())
