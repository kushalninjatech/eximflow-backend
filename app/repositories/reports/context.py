"""What a report's SQL needs from outside the database (ADR 0109): the tenant's today, time zone
and base currency, the report rate per currency (ADR 0103), the realisation periods of the
workspace's pack (ADR 0105) and, for a member limited to some legal entities, those entities
(ADR 0130 §3). Built by the service (the entities by the engine, from the session); the SQL
helpers here turn it into expressions.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Date, Integer, Numeric, String, and_, case, cast, func, literal, null
from sqlalchemy.sql.elements import ColumnElement

from app.validators.iso import minor_units


@dataclass(frozen=True, slots=True)
class BaseRate:
    """1 unit of a currency = `rate` units of the base currency, recorded on `rate_date`."""

    rate: Decimal
    rate_date: date


@dataclass(frozen=True, slots=True)
class DeadlinePeriod:
    """A realisation period (mirrors `app.packs.base.RealisationPeriod`)."""

    months: int
    effective_from: date | None = None
    effective_to: date | None = None
    currency: str | None = None


@dataclass(frozen=True, slots=True)
class ReportSqlContext:
    today: date
    now: datetime
    time_zone: str
    base_currency: str
    base_digits: int
    rates: Mapping[str, BaseRate] = field(default_factory=dict)
    periods: tuple[DeadlinePeriod, ...] = ()
    default_months: int | None = None
    # --- #299 sales report: the request's parameter filters (by key, as parsed) and, for a
    # report whose group-by is a parameter, its key under "group". Filled by the service.
    params: Mapping[str, object] = field(default_factory=dict)
    # --- end #299
    # --- #101 entity scope: the legal entities a restricted member may see (None: every one).
    # Set by the engine from the session (`app.db.entities.entity_scope`); every entity-scoped
    # table a source reads gets `entity_id IN (...)` through `in_scope` / `scoped_on`.
    entity_scope: frozenset[uuid.UUID] | None = None
    # --- end #101


# ---------------------------------------------------------------- expressions


def money_round(value: Any, digits: Any) -> ColumnElement[Any]:
    """Half away from zero (half up for the positive amounts reports show), like `round_money`."""
    return func.round(cast(value, Numeric), digits)


def rate_of(ctx: ReportSqlContext, currency: Any) -> ColumnElement[Any]:
    """The report rate to the base currency (1 for the base itself; NULL without a rate)."""
    whens = [(currency == code, literal(r.rate, Numeric(18, 8))) for code, r in ctx.rates.items()]
    return case(
        (currency == ctx.base_currency, literal(Decimal(1), Numeric(18, 8))),
        *whens,
        else_=null(),
    )


def rate_date_of(ctx: ReportSqlContext, currency: Any) -> ColumnElement[Any]:
    whens = [(currency == code, literal(r.rate_date, Date)) for code, r in ctx.rates.items()]
    if not whens:
        return cast(null(), Date)
    return case(*whens, else_=cast(null(), Date))


def base_exact(ctx: ReportSqlContext, amount: Any, currency: Any) -> ColumnElement[Any]:
    """`amount` in the base currency, not rounded: what totals add up before rounding once
    (`payments.ageing.exact_base`); NULL without a rate."""
    return case(
        (currency == ctx.base_currency, cast(amount, Numeric)),
        else_=cast(amount, Numeric) * rate_of(ctx, currency),
    )


def round_minor(value: Decimal, currency: str | None) -> Decimal:
    """Round once, half up, to the currency's ISO 4217 minor unit (2 when unknown): the rule of
    `payments.money.round_money`, which every money figure follows."""
    places = minor_units(currency) if currency else None
    quantum = Decimal(1).scaleb(-(2 if places is None else places))
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def to_base(ctx: ReportSqlContext, amount: Any, currency: Any) -> ColumnElement[Any]:
    """`amount` in the base currency, rounded once (`ageing.to_base`); NULL without a rate."""
    return case(
        (currency == ctx.base_currency, money_round(amount, ctx.base_digits)),
        else_=money_round(amount * rate_of(ctx, currency), ctx.base_digits),
    )


def _applies(p: DeadlinePeriod, on: Any, currency: Any) -> ColumnElement[bool]:
    conds: list[ColumnElement[bool]] = []
    if p.currency is not None:
        conds.append(currency == p.currency)
    if p.effective_from is not None:
        conds.append(on >= p.effective_from)
    if p.effective_to is not None:
        conds.append(on <= p.effective_to)
    return and_(*conds) if conds else literal(True)


def deadline_months(ctx: ReportSqlContext, on: Any, currency: Any) -> ColumnElement[Any]:
    """`RealisationScheme.deadline_months_for(on, currency)` as SQL: the first applicable
    currency-specific period, else the first applicable general one, else the default."""
    ordered = [p for p in ctx.periods if p.currency is not None] + [
        p for p in ctx.periods if p.currency is None
    ]
    default = (
        literal(ctx.default_months, Integer)
        if ctx.default_months is not None
        else cast(null(), Integer)
    )
    if not ordered:
        return default
    return case(
        *((_applies(p, on, currency), literal(p.months, Integer)) for p in ordered), else_=default
    )


def add_months(on: Any, months: Any) -> ColumnElement[Any]:
    """`payments_support.add_months` (the day clamped to the month's end) as SQL."""
    return cast(on + func.make_interval(0, months), Date)


def local_date(ctx: ReportSqlContext, at: Any) -> ColumnElement[Any]:
    """A timestamptz as a date in the workspace's time zone."""
    return cast(func.timezone(ctx.time_zone, at), Date)


def month_of(value: Any) -> ColumnElement[Any]:
    return cast(func.to_char(value, "YYYY-MM"), String)


def local_month(ctx: ReportSqlContext, at: Any) -> ColumnElement[Any]:
    return month_of(func.timezone(ctx.time_zone, at))


def days_between(later: Any, earlier: Any) -> ColumnElement[Any]:
    """Whole days (`date - date` is an integer in Postgres)."""
    return cast(later - earlier, Integer)


# --- #101 entity scope (ADR 0130 §3)


def in_scope(ctx: ReportSqlContext, *tables: Any) -> list[ColumnElement[bool]]:
    """`t.entity_id IN (...)` for each entity-scoped table or alias `t` when the reader is limited
    to some legal entities; nothing otherwise, so an unrestricted reader's SQL is unchanged.
    Explicit, not left to the ORM's loader criteria: a report's SQL is subqueries and LATERAL
    joins the ORM event isn't guaranteed to reach."""
    if ctx.entity_scope is None:
        return []
    allowed = sorted(ctx.entity_scope)
    return [t.entity_id.in_(allowed) for t in tables]


def scoped_on(ctx: ReportSqlContext, on: ColumnElement[bool], *tables: Any) -> ColumnElement[bool]:
    """A join condition with the scope of the joined tables: for an outer join the predicate
    belongs in ON (a row of another entity is not joined), never in WHERE (which would drop the
    row it hangs off)."""
    conds = in_scope(ctx, *tables)
    return and_(on, *conds) if conds else on


# --- end #101
