"""The SQL helpers mirror their Python twins exactly (ADR 0109): the realisation deadline (the
pack's period in force on the invoice date for its currency, months added with the day clamped
to the month's end) and the base-currency conversion (rounded once, half up)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Date, Numeric, String, column, literal, select, values

from app.core.constants import ActorType
from app.core.payment_constants import FxRateSource
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.packs.registry import get_pack
from app.repositories.reports.context import (
    BaseRate,
    DeadlinePeriod,
    ReportSqlContext,
    add_months,
    deadline_months,
    to_base,
)
from app.services.payments.ageing import ReportRate
from app.services.payments.ageing import to_base as py_to_base
from app.services.payments.money import round_money
from app.services.payments_support import add_months as py_add_months
from tests.integration.conftest import Workspace


def _ctx(periods: tuple[DeadlinePeriod, ...], default: int | None) -> ReportSqlContext:
    return ReportSqlContext(
        today=date(2026, 12, 1),
        now=datetime(2026, 12, 1, tzinfo=UTC),
        time_zone="UTC",
        base_currency="INR",
        base_digits=2,
        rates={"USD": BaseRate(Decimal("83.12345678"), date(2026, 11, 30))},
        periods=periods,
        default_months=default,
    )


async def test_deadline_sql_matches_the_pack(ws: Workspace) -> None:
    scheme = get_pack("IN").realisation
    assert scheme is not None
    ctx = _ctx(
        tuple(
            DeadlinePeriod(p.months, p.effective_from, p.effective_to, p.currency)
            for p in scheme.periods
        ),
        scheme.deadline_months,
    )
    start = date(2025, 1, 1)
    cases = [
        (start + timedelta(days=n), currency)
        for n in range(0, 760, 7)
        for currency in ("USD", "INR", "EUR")
    ]
    cases += [
        (date(2026, 1, 31), "USD"),
        (date(2025, 11, 13), "USD"),
        (date(2025, 11, 14), "USD"),
        (date(2026, 6, 4), "USD"),
        (date(2026, 6, 5), "USD"),
        (date(2026, 9, 30), "INR"),
        (date(2026, 10, 1), "INR"),
        (date(2024, 2, 29), "USD"),
    ]
    rows = values(column("on", Date), column("currency", String), name="cases").data(cases)
    months = deadline_months(ctx, rows.c.on, rows.c.currency)
    stmt = select(rows.c.on, rows.c.currency, add_months(rows.c.on, months))
    session_ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(session_ctx, ws.sessions) as s:
        got = (await s.execute(stmt)).all()
    assert len(got) == len(cases)
    for on, currency, deadline in got:
        expected_months = scheme.deadline_months_for(on, currency)
        expected = py_add_months(on, expected_months) if expected_months else None
        assert deadline == expected, (on, currency, deadline, expected)


async def test_base_conversion_matches_python(ws: Workspace) -> None:
    ctx = _ctx((), None)
    rate = ReportRate(
        "USD", Decimal("83.12345678"), date(2026, 11, 30), FxRateSource.BANK, uuid.uuid4(), False
    )
    amounts = [
        Decimal("0.01"),
        Decimal("0.005"),
        Decimal("12450.0000"),
        Decimal("4425.1234"),
        Decimal("999999.9999"),
        Decimal("1.0050"),
    ]
    session_ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(session_ctx, ws.sessions) as s:
        for amount in amounts:
            for currency in ("USD", "INR", "EUR"):
                sql = to_base(ctx, literal(amount, Numeric(18, 4)), literal(currency, String))
                got = (await s.execute(select(sql))).scalar_one()
                expected = py_to_base(amount, currency, "INR", rate if currency == "USD" else None)
                if currency == "INR":
                    # A displayed base figure is rounded once even in the base currency (a
                    # prorated balance can have more places); stored money already fits, so
                    # this equals `to_base` for every stored amount.
                    assert expected is not None
                    expected = round_money(expected, "INR")
                assert got == expected, (amount, currency, got, expected)
