"""Internal AI cost report (ADR 0214, plan §8.8): cost per meter, per job and per tenant against
revenue per meter, and a week-over-week alert when the cost of one metered item rises by half.

For our staff only (`scripts/ai_cost_report.py`, later the ops console): it shows model cost,
which the workspace never sees. Revenue needs prices, which are the owner's decision; without a
price file the report shows cost and volume only. Money is exact `Decimal` in USD.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.core import clock
from app.core.ai_usage import Meter, format_period, period_bounds, period_of
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.repositories.ai_usage import AIUsageRepository
from app.repositories.maintenance import MaintenanceRepository

ZERO = Decimal(0)
CENT = Decimal("0.0001")
# Alert when the cost of one item rises by this factor week over week (plan §8.8: +50%).
ALERT_RATIO = Decimal("1.5")
WEEK = timedelta(days=7)


@dataclass(frozen=True, slots=True)
class MeterLine:
    meter: str
    quantity: Decimal
    events: int
    cost_usd: Decimal
    # Set when a price per unit is known.
    revenue_usd: Decimal | None = None

    @property
    def cost_per_unit(self) -> Decimal | None:
        return (self.cost_usd / self.quantity).quantize(CENT) if self.quantity else None

    @property
    def margin_usd(self) -> Decimal | None:
        return None if self.revenue_usd is None else self.revenue_usd - self.cost_usd


@dataclass(frozen=True, slots=True)
class TaskLine:
    task: str
    runs: int
    cost_usd: Decimal


@dataclass(frozen=True, slots=True)
class CostAlert:
    meter: str
    last_week: Decimal
    week_before: Decimal

    @property
    def ratio(self) -> Decimal:
        return (self.last_week / self.week_before).quantize(Decimal("0.01"))


@dataclass(slots=True)
class TenantReport:
    tenant_id: uuid.UUID
    period: str
    meters: list[MeterLine] = field(default_factory=list)
    tasks: list[TaskLine] = field(default_factory=list)
    alerts: list[CostAlert] = field(default_factory=list)

    @property
    def cost_usd(self) -> Decimal:
        return sum((t.cost_usd for t in self.tasks), ZERO)

    @property
    def metered_cost_usd(self) -> Decimal:
        return sum((m.cost_usd for m in self.meters), ZERO)


def meter_lines(
    rows: Iterable[tuple[str, Decimal, int, Decimal]], prices: Mapping[str, Decimal]
) -> list[MeterLine]:
    out = []
    for meter, quantity, events, cost in rows:
        price = prices.get(meter)
        revenue = (price * quantity).quantize(CENT) if price is not None else None
        out.append(MeterLine(meter, quantity, events, cost, revenue))
    return out


def cost_alerts(
    last_week: Iterable[tuple[str, Decimal, int, Decimal]],
    week_before: Iterable[tuple[str, Decimal, int, Decimal]],
    *,
    ratio: Decimal = ALERT_RATIO,
) -> list[CostAlert]:
    """Meters whose cost per item rose by `ratio` or more; a meter new this week, or free the
    week before, has nothing to compare with."""

    def per_unit(rows: Iterable[tuple[str, Decimal, int, Decimal]]) -> dict[str, Decimal]:
        return {m: c / q for m, q, _n, c in rows if q > 0}

    now, before = per_unit(last_week), per_unit(week_before)
    alerts = []
    for meter, unit_cost in sorted(now.items()):
        prior = before.get(meter)
        if prior is None or prior <= 0:
            continue
        if unit_cost >= prior * ratio:
            alerts.append(CostAlert(meter, unit_cost.quantize(CENT), prior.quantize(CENT)))
    return alerts


def parse_prices(raw: Mapping[str, object]) -> dict[str, Decimal]:
    """`{"document_pages_read": "0.05", …}` (USD per unit) from a JSON file; strings or ints
    only, so a float never becomes a price."""
    prices: dict[str, Decimal] = {}
    for meter, value in raw.items():
        if meter not in Meter._value2member_map_:
            raise ValueError(f"unknown meter in prices: {meter}")
        if isinstance(value, bool) or not isinstance(value, str | int):
            raise ValueError(f'price for {meter} must be a string like "0.05"')
        price = Decimal(value)
        if not price.is_finite() or price < 0:
            raise ValueError(f"price for {meter} must be zero or more")
        prices[meter] = price
    return prices


async def tenant_report(
    ctx: TenantContext,
    sessions: SessionMaker,
    *,
    period: date | None = None,
    prices: Mapping[str, Decimal] | None = None,
    now: datetime | None = None,
) -> TenantReport:
    at = now or clock.now()
    async with tenant_session(ctx, sessions) as session:
        repo = AIUsageRepository(session)
        zone = await repo.time_zone(ctx.tenant_id)
        when = period or period_of(at, zone)
        start, end = period_bounds(when, zone)
        report = TenantReport(ctx.tenant_id, format_period(when))
        report.meters = meter_lines(await repo.meter_costs(start, end), prices or {})
        report.tasks = [TaskLine(*row) for row in await repo.task_costs(start, end)]
        report.alerts = cost_alerts(
            await repo.meter_costs(at - WEEK, at), await repo.meter_costs(at - 2 * WEEK, at - WEEK)
        )
    return report


async def build_report(
    sessions: SessionMaker,
    *,
    tenant_id: uuid.UUID | None = None,
    period: date | None = None,
    prices: Mapping[str, Decimal] | None = None,
    max_tenants: int = 5000,
) -> list[TenantReport]:
    """One report per active tenant (or the one asked for), each in its own RLS transaction."""
    if tenant_id is not None:
        tenants = [tenant_id]
    else:
        async with system_session(sessions) as s:
            tenants = await MaintenanceRepository(s).active_tenant_ids(limit=max_tenants)
    out = []
    for tid in tenants:
        ctx = TenantContext(tenant_id=tid, actor_type=ActorType.SYSTEM)
        out.append(await tenant_report(ctx, sessions, period=period, prices=prices))
    return out
