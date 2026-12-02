"""In-memory `LockStore` (tests, single-process local runs). TTLs follow `app.core.clock`."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta

from app.clients.locks.base import LockStoreUnavailableError
from app.core import clock


class MemoryLockStore:
    def __init__(self) -> None:
        self._locks: dict[str, tuple[str, datetime]] = {}
        self._flags: dict[str, datetime] = {}
        self.healthy = True

    def _check(self) -> None:
        if not self.healthy:
            raise LockStoreUnavailableError("memory lock store is down")

    async def acquire(self, key: str, ttl_s: int) -> str | None:
        self._check()
        now = clock.now()
        held = self._locks.get(key)
        if held is not None and held[1] > now:
            return None
        token = secrets.token_hex(16)
        self._locks[key] = (token, now + timedelta(seconds=ttl_s))
        return token

    async def release(self, key: str, token: str) -> bool:
        self._check()
        held = self._locks.get(key)
        if held is None or held[0] != token:
            return False
        del self._locks[key]
        return True

    async def set_flag(self, key: str, ttl_s: int) -> None:
        self._check()
        self._flags[key] = clock.now() + timedelta(seconds=ttl_s)

    async def take_flag(self, key: str) -> bool:
        self._check()
        expires = self._flags.pop(key, None)
        return expires is not None and expires > clock.now()

    def held(self, key: str) -> bool:
        lock = self._locks.get(key)
        return lock is not None and lock[1] > clock.now()
