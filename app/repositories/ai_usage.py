"""AI usage events, monthly rollups and allowances (ADR 0214). RLS scopes every query to the
session's tenant; `tenants` (global, read-only here) gives the workspace's time zone."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Text, and_, cast, func, literal, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ai_usage import (
    AllowanceBehaviour,
    Meter,
    candidate_periods,
    is_paused,
    period_of,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.models.ai_run import AIRun
from app.models.ai_usage import AIUsageAllowance, AIUsageEvent, AIUsageMonthly
from app.models.tenant import Tenant


@dataclass(frozen=True, slots=True)
class MonthlyTotals:
    quantity: Decimal
    overage_quantity: Decimal
    events: int
    cost_usd: Decimal


class AIUsageRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ------------------------------------------------------------ the workspace

    async def time_zone(self, tenant_id: uuid.UUID) -> str:
        zone = await self.db.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id))
        return zone or "UTC"

    # ------------------------------------------------------------ recording

    async def lock_key(self, tenant_id: uuid.UUID, key: str) -> None:
        """Serialise writers of one idempotency key until this transaction ends (a uniqueness
        constraint can't span partitions without the partition key)."""
        await self.db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(
                        literal("ai_usage:")
                        + cast(literal(str(tenant_id)), Text)
                        + literal(":")
                        + literal(key),
                        0,
                    )
                )
            )
        )

    async def by_key(self, key: str) -> AIUsageEvent | None:
        stmt = select(AIUsageEvent).where(AIUsageEvent.idempotency_key == key).limit(1)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def monthly_for_update(
        self, tenant_id: uuid.UUID, period: date, meter: Meter
    ) -> AIUsageMonthly:
        """The period's row for the meter, created if missing, locked until commit."""
        await self.db.execute(
            insert(AIUsageMonthly)
            .values(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                period=period,
                meter=meter.value,
                quantity=Decimal(0),
                overage_quantity=Decimal(0),
                events=0,
                cost_usd=Decimal(0),
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "period", "meter"])
        )
        stmt = (
            select(AIUsageMonthly)
            .where(AIUsageMonthly.period == period, AIUsageMonthly.meter == meter.value)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one()

    async def add_event(self, event: AIUsageEvent) -> AIUsageEvent:
        self.db.add(event)
        await self.db.flush()
        return event

    async def flush(self) -> None:
        await self.db.flush()

    # ------------------------------------------------------------ allowances

    async def allowance(self, meter: Meter, *, lock: bool = False) -> AIUsageAllowance | None:
        stmt = select(AIUsageAllowance).where(AIUsageAllowance.meter == meter.value)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def allowances(self) -> builtins.list[AIUsageAllowance]:
        stmt = select(AIUsageAllowance).order_by(AIUsageAllowance.meter)
        return list((await self.db.execute(stmt)).scalars())

    async def add_allowance(self, row: AIUsageAllowance) -> AIUsageAllowance:
        self.db.add(row)
        await self.db.flush()
        await self.db.refresh(row)
        return row

    async def paused_meters(self, at: datetime) -> frozenset[Meter]:
        """Meters whose `pause` allowance this period's usage has reached. One query: the
        workspace's zone decides which of the candidate periods is current."""
        stmt = (
            select(
                AIUsageAllowance.meter,
                AIUsageAllowance.included_quantity,
                Tenant.timezone,
                AIUsageMonthly.period,
                AIUsageMonthly.quantity,
            )
            .join(Tenant, Tenant.id == AIUsageAllowance.tenant_id)
            .outerjoin(
                AIUsageMonthly,
                and_(
                    AIUsageMonthly.tenant_id == AIUsageAllowance.tenant_id,
                    AIUsageMonthly.meter == AIUsageAllowance.meter,
                    AIUsageMonthly.period.in_(candidate_periods(at)),
                ),
            )
            .where(
                AIUsageAllowance.behaviour == AllowanceBehaviour.PAUSE.value,
                AIUsageAllowance.included_quantity.is_not(None),
            )
        )
        used: dict[str, Decimal] = {}
        included: dict[str, Decimal] = {}
        for meter, quota, zone, period, quantity in (await self.db.execute(stmt)).all():
            if quota is None:  # pragma: no cover - excluded by the query
                continue
            included[meter] = quota
            current = period is not None and period == period_of(at, zone)
            used[meter] = used.get(meter, Decimal(0)) + (quantity if current else Decimal(0))
        return frozenset(
            Meter(m)
            for m, quota in included.items()
            if is_paused(used[m], quota, AllowanceBehaviour.PAUSE)
        )

    # ------------------------------------------------------------ reads

    async def monthly(self, period: date) -> builtins.list[AIUsageMonthly]:
        stmt = (
            select(AIUsageMonthly)
            .where(AIUsageMonthly.period == period)
            .order_by(AIUsageMonthly.meter)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def monthly_row(self, period: date, meter: Meter) -> AIUsageMonthly | None:
        stmt = select(AIUsageMonthly).where(
            AIUsageMonthly.period == period, AIUsageMonthly.meter == meter.value
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def count_events(self, period: date, meter: Meter | None = None) -> int:
        stmt = select(func.count()).select_from(AIUsageEvent).where(AIUsageEvent.period == period)
        if meter is not None:
            stmt = stmt.where(AIUsageEvent.meter == meter.value)
        return int((await self.db.execute(stmt)).scalar_one())

    async def events(
        self, period: date, meter: Meter | None = None, *, limit: int
    ) -> builtins.list[AIUsageEvent]:
        stmt = (
            select(AIUsageEvent)
            .where(AIUsageEvent.period == period)
            .order_by(AIUsageEvent.occurred_at, AIUsageEvent.id)
            .limit(limit)
        )
        if meter is not None:
            stmt = stmt.where(AIUsageEvent.meter == meter.value)
        return list((await self.db.execute(stmt)).scalars())

    # ------------------------------------------------------------ rollup

    async def periods_since(self, since: date) -> builtins.list[tuple[date, str]]:
        """(period, meter) pairs with events or a monthly row from `since` on."""
        events = select(AIUsageEvent.period, AIUsageEvent.meter).where(AIUsageEvent.period >= since)
        rows = select(AIUsageMonthly.period, AIUsageMonthly.meter).where(
            AIUsageMonthly.period >= since
        )
        union = events.union(rows).subquery()
        stmt = select(union.c.period, union.c.meter).order_by(union.c.period, union.c.meter)
        return [(p, m) for p, m in (await self.db.execute(stmt)).all()]

    async def totals_from_events(self, period: date, meter: Meter) -> MonthlyTotals:
        """What the events of a period say, summed exactly (no float on the way)."""
        sums = (
            await self.db.execute(
                select(
                    func.coalesce(func.sum(AIUsageEvent.quantity), 0),
                    func.coalesce(func.sum(AIUsageEvent.overage_quantity), 0),
                    func.count(),
                ).where(AIUsageEvent.period == period, AIUsageEvent.meter == meter.value)
            )
        ).one()
        runs = (
            select(func.unnest(AIUsageEvent.ai_run_ids).label("run_id"))
            .where(AIUsageEvent.period == period, AIUsageEvent.meter == meter.value)
            .distinct()
            .subquery()
        )
        cost = await self.db.scalar(
            select(func.coalesce(func.sum(AIRun.cost_usd), 0)).where(
                AIRun.id.in_(select(runs.c.run_id))
            )
        )
        return MonthlyTotals(
            quantity=Decimal(sums[0]),
            overage_quantity=Decimal(sums[1]),
            events=int(sums[2]),
            cost_usd=Decimal(cost or 0),
        )

    async def set_totals(self, row: AIUsageMonthly, totals: MonthlyTotals, *, at: datetime) -> None:
        await self.db.execute(
            update(AIUsageMonthly)
            .where(AIUsageMonthly.id == row.id)
            .values(
                quantity=totals.quantity,
                overage_quantity=totals.overage_quantity,
                events=totals.events,
                cost_usd=totals.cost_usd,
                rolled_up_at=at,
            )
            .execution_options(synchronize_session=False)
        )

    # ------------------------------------------------------------ cost report (internal)

    async def meter_costs(
        self, start: datetime, end: datetime
    ) -> builtins.list[tuple[str, Decimal, int, Decimal]]:
        """Per meter in [start, end): quantity, events, and the model cost of the distinct AI
        runs behind them (ADR 0015 `ai_runs.cost_usd`)."""
        rows = await self.db.execute(
            text(
                """
                WITH ev AS (
                  SELECT meter, quantity, ai_run_ids FROM ai_usage_events
                  WHERE occurred_at >= :start AND occurred_at < :end
                ), q AS (
                  SELECT meter, SUM(quantity) AS qty, COUNT(*) AS n FROM ev GROUP BY meter
                ), r AS (
                  SELECT DISTINCT meter, unnest(ai_run_ids) AS run_id FROM ev
                ), c AS (
                  SELECT r.meter, SUM(a.cost_usd) AS cost
                  FROM r JOIN ai_runs a ON a.id = r.run_id GROUP BY r.meter
                )
                SELECT q.meter, q.qty, q.n, COALESCE(c.cost, 0)
                FROM q LEFT JOIN c ON c.meter = q.meter ORDER BY q.meter
                """
            ),
            {"start": start, "end": end},
        )
        return [(str(m), Decimal(q), int(n), Decimal(c)) for m, q, n, c in rows.all()]

    async def task_costs(
        self, start: datetime, end: datetime
    ) -> builtins.list[tuple[str, int, Decimal]]:
        """Per AI task in [start, end): runs and model cost, metered or not (shadow, evals,
        deferred runs all cost something)."""
        stmt = (
            select(AIRun.task, func.count(), func.coalesce(func.sum(AIRun.cost_usd), 0))
            .where(AIRun.created_at >= start, AIRun.created_at < end)
            .group_by(AIRun.task)
            .order_by(AIRun.task)
        )
        return [(t, int(n), Decimal(c)) for t, n, c in (await self.db.execute(stmt)).all()]

    # ------------------------------------------------------------ partitions

    async def ensure_partitions(self, start: date, months: int) -> int:
        result = await self.db.execute(
            text("SELECT ensure_ai_usage_partitions(:start, :months)"),
            {"start": start, "months": months},
        )
        return int(result.scalar_one())


@asynccontextmanager
async def ai_usage_repository(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession] = SessionFactory
) -> AsyncIterator[AIUsageRepository]:
    """One short tenant transaction (commits on exit)."""
    async with tenant_session(ctx, factory) as session:
        yield AIUsageRepository(session)
