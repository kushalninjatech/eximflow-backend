"""Report service without a database (ADR 0109, 0110): the catalogue follows the role and the
pack, requests are validated as the caller sees the report, rates come from ADR 0103's rule, rows
become cells in the workspace's zone, group blocks follow the page, missing rates are named."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.exceptions import NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.payment_constants import FxRateSource
from app.core.permissions import Permission, permissions_for
from app.core.report_constants import ColumnType, ReportKey
from app.core.reports import Column, ReportRequest
from app.core.tenancy import TenantContext
from app.models.payments import FxRateRecord
from app.models.tenant import Tenant
from app.packs.registry import get_pack
from app.repositories.reports import (
    Aggregate,
    Amount,
    GroupAggregate,
    ReportPage,
    ReportSqlContext,
    ReportTotals,
)
from app.repositories.reports.context import round_minor
from app.services.payments.ageing import ReportRate, exact_base
from app.services.payments.money import round_money
from app.services.report_service import ReportService, cell, group_key, pack_terms

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
ALPHA = uuid.uuid4()


class FakeTenants:
    def __init__(self, country: str = "IN", currency: str = "INR", zone: str = "Asia/Kolkata"):
        self.tenant = Tenant(
            name="Synthetic Exports",
            slug="synthetic",
            home_cell="test-1",
            country=country,
            base_currency=currency,
            timezone=zone,
        )

    async def get(self, _id: uuid.UUID) -> Tenant:
        return self.tenant


class FakeReports:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []
        self.requests: list[tuple[ReportRequest, ReportSqlContext]] = []
        self.groups_asked: list[Any] = []
        self.rates: list[FxRateRecord] = []
        self.totals_result = ReportTotals(Aggregate(), [])

    async def page(
        self,
        request: ReportRequest,
        ctx: ReportSqlContext,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> ReportPage:
        self.requests.append((request, ctx))
        return ReportPage(self.rows, "next" if limit == 1 else None)

    async def totals(
        self, request: ReportRequest, ctx: ReportSqlContext, *, groups: Any = None
    ) -> ReportTotals:
        self.groups_asked.append(groups)
        return self.totals_result

    async def count(self, request: ReportRequest, ctx: ReportSqlContext) -> int:
        return len(self.rows)

    async def stream(self, *a: Any, **kw: Any) -> AsyncIterator[list[dict[str, Any]]]:
        yield self.rows

    async def rates_with(self, currency: str, *, on: date, max_age_days: int) -> list[FxRateRecord]:
        return self.rates


def _service(
    role: Role = Role.OWNER,
    reports: FakeReports | None = None,
    tenants: FakeTenants | None = None,
    permissions: frozenset[Permission] | None = None,
) -> ReportService:
    return ReportService(
        CTX,
        permissions if permissions is not None else permissions_for(role),
        reports or FakeReports(),  # type: ignore[arg-type]
        tenants or FakeTenants(),  # type: ignore[arg-type]
    )


def _rate(base: str, quote: str, rate: str, day: date, source: str = "bank") -> FxRateRecord:
    return FxRateRecord(
        id=uuid.uuid4(), base=base, quote=quote, rate=Decimal(rate), rate_date=day, source=source
    )


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


async def test_catalogue_follows_the_pack_and_the_role() -> None:
    india = await _service().catalogue()
    assert [i.key for i in india.items] == list(ReportKey)
    assert (india.base_currency, india.time_zone) == ("INR", "Asia/Kolkata")
    register = next(i for i in india.items if i.key is ReportKey.EXPORT_REGISTER)
    labels = {c.key: c.label for c in register.columns}
    assert labels["declaration_number"] == "Shipping bill number"
    assert labels["certificate_number"] == "e-BRC number"
    assert register.formats[-1].value == "pdf"
    germany = await _service(tenants=FakeTenants("DE", "EUR", "Europe/Berlin")).catalogue()
    keys = {i.key for i in germany.items}
    assert ReportKey.REALISATION_PENDING not in keys
    viewer = await _service(Role.VIEWER).catalogue()
    book = next(i for i in viewer.items if i.key is ReportKey.ORDER_BOOK)
    assert "unit_cost" not in {c.key for c in book.columns}
    assert all(c.restricted is None for c in book.columns)
    nobody = await _service(permissions=frozenset({Permission.TENANT_READ})).catalogue()
    assert nobody.items == []


async def test_unknown_unavailable_and_forbidden_reports() -> None:
    with pytest.raises(NotFoundError):
        await _service().prepare("profit-and-loss", filters={}, group_by=None, sort=None)
    with pytest.raises(NotFoundError):
        await _service(tenants=FakeTenants("DE", "EUR")).prepare(
            "realisation-pending", filters={}, group_by=None, sort=None
        )
    with pytest.raises(PermissionDeniedError):
        await _service(permissions=frozenset({Permission.TENANT_READ})).prepare(
            "order-book", filters={}, group_by=None, sort=None
        )


async def test_prepare_builds_the_sql_context_with_rates() -> None:
    reports = FakeReports()
    today = date(2026, 12, 1)
    reports.rates = [
        _rate("USD", "INR", "84.00", today - timedelta(days=1)),
        _rate("INR", "EUR", "0.0111", today - timedelta(days=2), source="manual"),
        _rate("GBP", "INR", "105.00", today - timedelta(days=40)),  # too old
    ]
    prep = await _service(reports=reports).prepare(
        "order-book", filters={}, group_by=None, sort=None
    )
    sql = prep.sql
    assert (sql.today, sql.time_zone, sql.base_currency, sql.base_digits) == (
        date(2026, 12, 1),
        "Asia/Kolkata",
        "INR",
        2,
    )
    assert sql.rates["USD"].rate == Decimal("84.00")
    assert sql.rates["EUR"].rate == Decimal("90.09009009")  # the inverse, 8 decimals
    assert "GBP" not in sql.rates
    # The pack's realisation periods reach the SQL.
    assert sql.periods
    assert sql.default_months == 9
    banked = await _service(reports=reports).prepare(
        "receivables-ageing", filters={"rate_source": "bank"}, group_by=None, sort=None
    )
    assert set(banked.rates) == {"USD"}
    assert banked.rates["USD"].source is FxRateSource.BANK


async def test_reports_without_base_columns_skip_the_rate_lookup() -> None:
    reports = FakeReports()
    reports.rates = [_rate("USD", "INR", "84.00", date(2026, 11, 30))]
    prep = await _service(reports=reports).prepare(
        "shipment-register", filters={}, group_by=None, sort=None
    )
    assert prep.rates == {}


async def test_viewer_requests_are_checked_against_what_they_see() -> None:
    viewer = _service(Role.VIEWER)
    with pytest.raises(ValidationFailedError):
        await viewer.prepare("order-book", filters={}, group_by="supplier", sort=None)
    with pytest.raises(ValidationFailedError):
        await viewer.prepare("order-book", filters={}, group_by=None, sort="unit_cost")
    prep = await viewer.prepare("receivables-ageing", filters={}, group_by=None, sort=None)
    assert prep.report.column("outstanding") is None
    assert prep.visibility.amounts is False


async def test_check_view_for_shared_views_uses_the_least_visibility() -> None:
    owner = _service()
    await owner.check_view(ReportKey.ORDER_BOOK, filters={}, group_by="supplier", shared=False)
    with pytest.raises(ValidationFailedError):
        await owner.check_view(ReportKey.ORDER_BOOK, filters={}, group_by="supplier", shared=True)
    with pytest.raises(NotFoundError):
        await _service(tenants=FakeTenants("DE", "EUR")).check_view(
            ReportKey.REALISATION_PENDING, filters={}, group_by=None, shared=False
        )


async def test_data_rows_groups_rates_and_notes() -> None:
    order = uuid.uuid4()
    rows = [
        {
            "row_id": uuid.uuid4(),
            "order_id": order,
            "order_ref": "SO/26-27/0001",
            "customer_id": ALPHA,
            "customer": "Alpha GmbH",
            "currency": "EUR",
            "balance_value": Decimal("1500.00"),
            "balance_value_base": None,
            "latest_ship_date": date(2026, 11, 20),
            "days_late": 11,
            "order_status": "confirmed",
        }
    ]
    reports = FakeReports(rows)
    reports.totals_result = ReportTotals(
        Aggregate(1, {"balance_value": [Amount("EUR", Decimal("1500.00"))]}),
        [GroupAggregate(ALPHA, "Alpha GmbH", Aggregate(1, {"balance_value": []}))],
    )
    data = await _service(reports=reports).data(
        "order-book",
        filters='{"currency": "eur"}',
        group_by="customer",
        sort="-days_late",
        cursor=None,
        limit=1,
    )
    assert data.filters == {"currency": "EUR"}
    assert (data.group_by, data.sort, data.next_cursor) == ("customer", "-days_late", "next")
    assert reports.groups_asked == [[ALPHA]]
    [row] = data.rows
    assert row.group == str(ALPHA)
    assert row.links == {"order_ref": order}
    assert row.values["balance_value"] == Decimal("1500.00")
    assert row.values["latest_ship_date"] == date(2026, 11, 20)
    [group] = data.groups
    assert (group.key, group.label, group.count) == (str(ALPHA), "Alpha GmbH", 1)
    assert data.missing_rates == ["EUR"]
    assert data.notes
    assert data.generated_at.utcoffset() == timedelta(hours=5, minutes=30)


def test_cells() -> None:
    tz = ZoneInfo(FakeTenants().tenant.timezone)
    when = datetime(2026, 11, 30, 20, 0, tzinfo=UTC)
    assert cell(Column("etd", ColumnType.DATETIME), when, tz) == when.astimezone(tz)
    assert cell(Column("n", ColumnType.INTEGER), Decimal(3), tz) == 3
    assert cell(Column("m", ColumnType.MONEY), 5, tz) == Decimal(5)
    assert cell(Column("b", ColumnType.BOOLEAN), 1, tz) is True
    assert cell(Column("t", ColumnType.TEXT), uuid.UUID(int=1), tz) == str(uuid.UUID(int=1))
    assert cell(Column("t", ColumnType.TEXT), None, tz) is None
    assert group_key(None) is None
    assert group_key(date(2026, 1, 2)) == "2026-01-02"


def test_pack_terms() -> None:
    india = pack_terms(get_pack("IN"))
    assert india.realisation
    assert india.incentives
    assert india.labels["port"] == "Port code"
    assert india.labels["fob_value"] == "FOB value"
    assert "RODTEP" in india.programmes
    bare = pack_terms(get_pack(None))
    assert not bare.realisation
    assert "certificate_number" not in bare.labels


@pytest.mark.parametrize("currency", ["USD", "JPY", "KWD", "INR", "XXX", None])
@pytest.mark.parametrize(
    "value",
    ["0.005", "0.015", "2.675", "832.9125", "1108.3333333333", "0.0005", "-0.005", "12345.6785"],
)
def test_report_totals_round_like_round_money(value: str, currency: str | None) -> None:
    amount = Decimal(value)
    expected = (
        round_money(amount, currency or "USD")
        if currency
        else amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    )
    assert round_minor(amount, currency) == expected


def test_exact_base_is_unrounded() -> None:
    rate = ReportRate(
        "USD", Decimal("83.125"), date(2026, 11, 30), FxRateSource.BANK, uuid.uuid4(), False
    )
    assert exact_base(Decimal("10.02"), "USD", "INR", rate) == Decimal("832.91250")
    assert exact_base(Decimal("10.02"), "INR", "INR", None) == Decimal("10.02")
    assert exact_base(Decimal("10.02"), "EUR", "INR", None) is None
