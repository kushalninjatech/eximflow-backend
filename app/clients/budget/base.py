"""Counters for per-tenant AI budgets and rate limits (ADR 0013). Vendor-free.

Amounts are integers in micro-units (the caller converts Decimal money exactly), never floats.
Keys are built by `app.ai.router.budget.BudgetGuard` and always contain the tenant id.
"""

from __future__ import annotations

from typing import Protocol


class BudgetStore(Protocol):
    async def get(self, key: str) -> int:
        """Current value of a counter (0 when absent or expired)."""
        ...

    async def incr(self, key: str, amount: int, ttl_s: int) -> int:
        """Add `amount`, (re)arm the TTL when the key is new, and return the new value."""
        ...

    async def close(self) -> None: ...


class BudgetStoreUnavailableError(Exception):
    """The counter store can't be reached. The guard fails closed (defers the AI call)."""
