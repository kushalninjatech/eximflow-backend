"""Lock store factory — `LOCK_STORE=redis | memory` (memory: development/test only)."""

from __future__ import annotations

from functools import lru_cache

from app.clients.locks.base import LockStore
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_lock_store(settings: Settings) -> LockStore:
    match settings.lock_store:
        case "redis":
            from app.clients.locks.redis import RedisLockStore
            from app.core.redis import get_redis

            return RedisLockStore(get_redis())
        case "memory" if settings.allows_fakes:
            from app.clients.locks.fake import MemoryLockStore

            return MemoryLockStore()
    raise ConfigError(f"Unsupported lock store: {settings.lock_store!r}")


@lru_cache
def get_lock_store() -> LockStore:
    return build_lock_store(get_settings())
