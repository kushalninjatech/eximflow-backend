"""Per-tenant AI budget (USD per UTC day) and rate limit (runs per minute), ADR 0013.

Counters live in a `BudgetStore` (Redis in cells). Money is converted to integer micro-units
(1e-8 USD) exactly, so concurrent increments never accumulate float error. When the store is
unreachable the guard fails closed: the run is deferred, never sent unmetered.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal

from app.ai.router.costs import COST_QUANTUM
from app.clients.budget.base import BudgetStore
from app.core import clock

DAY_S = 86_400
MINUTE_S = 60

type BudgetPolicy = Callable[[uuid.UUID], Decimal]


def to_units(amount: Decimal) -> int:
    return int((amount / COST_QUANTUM).to_integral_value())


def from_units(units: int) -> Decimal:
    return Decimal(units) * COST_QUANTUM


class BudgetGuard:
    def __init__(
        self,
        store: BudgetStore,
        *,
        daily_budget_usd: Decimal | BudgetPolicy,
        requests_per_minute: int,
    ) -> None:
        self._store = store
        self._policy: BudgetPolicy = (
            daily_budget_usd if callable(daily_budget_usd) else (lambda _t: daily_budget_usd)
        )
        self._rpm = requests_per_minute

    @staticmethod
    def _spend_key(tenant_id: uuid.UUID) -> str:
        return f"ai:spend:{tenant_id}:{clock.now():%Y%m%d}"

    @staticmethod
    def _rate_key(tenant_id: uuid.UUID) -> str:
        return f"ai:rate:{tenant_id}:{clock.now():%Y%m%d%H%M}"

    async def acquire_rate(self, tenant_id: uuid.UUID) -> bool:
        """Count one run against this minute's window; False when the tenant is over its limit."""
        count = await self._store.incr(self._rate_key(tenant_id), 1, MINUTE_S * 2)
        return count <= self._rpm

    async def spent_today(self, tenant_id: uuid.UUID) -> Decimal:
        return from_units(await self._store.get(self._spend_key(tenant_id)))

    async def can_spend(self, tenant_id: uuid.UUID, estimate: Decimal) -> bool:
        return await self.spent_today(tenant_id) + estimate <= self._policy(tenant_id)

    async def record_spend(self, tenant_id: uuid.UUID, amount: Decimal) -> Decimal:
        if amount <= 0:
            return await self.spent_today(tenant_id)
        units = await self._store.incr(self._spend_key(tenant_id), to_units(amount), DAY_S * 2)
        return from_units(units)
