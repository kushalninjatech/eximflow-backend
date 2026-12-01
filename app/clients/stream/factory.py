"""Stream bus factory — `STREAM_PROVIDER=redis | memory` (memory: development/test only)."""

from __future__ import annotations

from functools import lru_cache

from app.clients.stream.base import StreamBus
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_stream_bus(settings: Settings) -> StreamBus:
    match settings.stream_provider:
        case "redis":
            from app.clients.stream.redis import RedisStreamBus
            from app.core.redis import get_redis

            return RedisStreamBus(get_redis(), prefix=f"stream:{settings.cell_id}")
        case "memory" if settings.allows_fakes:
            from app.clients.stream.fake import MemoryStreamBus

            return MemoryStreamBus()
    raise ConfigError(f"Unsupported stream provider: {settings.stream_provider!r}")


@lru_cache
def get_stream_bus() -> StreamBus:
    return build_stream_bus(get_settings())
