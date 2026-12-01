"""In-memory `BudgetStore` (tests, single-process local runs). TTLs follow `app.core.clock`."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.clients.budget.base import BudgetStoreUnavailableError
from app.core import clock


class MemoryBudgetStore:
    def __init__(self) -> None:
        self._values: dict[str, tuple[int, datetime]] = {}
        self.healthy = True

    def _check(self) -> None:
        if not self.healthy:
            raise BudgetStoreUnavailableError("memory budget store is down")

    async def get(self, key: str) -> int:
        self._check()
        entry = self._values.get(key)
        if entry is None or entry[1] <= clock.now():
            return 0
        return entry[0]

    async def incr(self, key: str, amount: int, ttl_s: int) -> int:
        self._check()
        now = clock.now()
        value, expires = self._values.get(key, (0, now))
        if expires <= now:
            value, expires = 0, now + timedelta(seconds=ttl_s)
        value += amount
        self._values[key] = (value, expires)
        return value

    async def close(self) -> None:
        return None
