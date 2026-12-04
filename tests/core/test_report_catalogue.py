"""The report catalogue (ADR 0109): every definition is consistent, jurisdiction labels come from
the pack, hidden columns take their filters and groups with them, and request parsing is strict."""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.core import copy
from app.core.constants import Role
from app.core.exceptions import ValidationFailedError
from app.core.permissions import Permission, permissions_for
from app.core.report_constants import (
    REPORT_FILTERS_MAX_BYTES,
    ColumnType,
    FilterType,
    ReportKey,
    ReportRequirement,
    Sensitivity,
)
from app.core.reports import (
    CATALOGUE,
    DateRange,
    PackTerms,
    Sort,
    Visibility,
    available,
    decode_filters,
    may_open,
    page_of,
    parse_filters,
    parse_group,
    parse_request,
    parse_sort,
    report_of_page,
    resolve,
    visible,
)
from app.core.shipment_constants import ViewPage

ALL = Visibility(costs=True, amounts=True)
NONE = Visibility(costs=False, amounts=False)
IN_TERMS = PackTerms(
    realisation=True,
    incentives=True,
    labels={"declaration_number": "Shipping bill number", "port": "Port code"},
    programmes={"RODTEP": "RoDTEP", "IGST_REFUND": "IGST refund"},
)


@pytest.mark.parametrize("key", list(ReportKey))
def test_every_report_is_consistent(key: ReportKey) -> None:
    report = CATALOGUE[key]
    assert report.title == copy.REPORT_TITLES[key.value]
    assert report.description
    keys = [c.key for c in report.columns]
    assert len(keys) == len(set(keys)), "duplicate column"
    for c in report.columns:
        assert c.title, c.key
        if c.type is ColumnType.MONEY:
            assert c.base_currency or c.currency_column in keys, c.key
        if c.type is ColumnType.QUANTITY:
            assert c.unit_column in keys, c.key
        if c.type is ColumnType.REF:
            assert c.link_column, c.key
            assert c.link_type, c.key
        if c.base_of is not None:
            assert c.base_currency
            assert c.base_of in keys
            assert c.strict_total
        if c.exact_column is not None:
            # Rounded per row: totals add the unrounded helper and round once.
            assert c.type is ColumnType.MONEY, c.key
            assert c.summable, c.key
        if c.summable:
            assert c.type in {ColumnType.MONEY, ColumnType.QUANTITY, ColumnType.INTEGER}, c.key
    for f in report.filters:
        assert f.title, f.key
        if f.type is FilterType.TEXT:
            assert f.columns, f.key
            assert set(f.columns) <= set(keys), f.key
        if f.type is FilterType.ENUM and key is not ReportKey.INCENTIVES_PENDING:
            assert f.options, f.key
        if f.type is FilterType.DATE_RANGE:
            column = report.column(f.target)
            assert column is not None
            assert column.type in {ColumnType.DATE, ColumnType.DATETIME}
    for g in report.groups:
        assert g.title, g.key
        # A group's label is a column of the report, or a month the source computes.
        assert g.label_column in keys or g.label_column.endswith("_month"), g.key
    assert report.column(report.default_sort.column) is not None
    assert report.screen.startswith("RPT-")


def test_seven_p0_reports_and_their_screens() -> None:
    # The P0 reports come first, in screen order; P1 report tickets append theirs after them.
    assert [r.screen for r in CATALOGUE.values()][:7] == [f"RPT-0{n}" for n in range(3, 10)]


@pytest.mark.parametrize("role", list(Role))
def test_every_role_may_open_the_p0_reports(role: Role) -> None:
    perms = permissions_for(role)
    assert all(may_open(r, perms) for r in CATALOGUE.values())


def test_a_role_without_read_permissions_opens_nothing() -> None:
    assert not any(may_open(r, {Permission.TENANT_READ}) for r in CATALOGUE.values())
    ageing = CATALOGUE[ReportKey.RECEIVABLES_AGEING]
    assert may_open(ageing, {Permission.FINANCE_READ})


def test_pack_decides_which_reports_exist_and_their_labels() -> None:
    bare = PackTerms()
    assert not available(CATALOGUE[ReportKey.REALISATION_PENDING], bare)
    assert not available(CATALOGUE[ReportKey.INCENTIVES_PENDING], bare)
    assert available(CATALOGUE[ReportKey.EXPORT_REGISTER], bare)
    # Without a realisation scheme the register drops its realisation columns and their filter.
    register = resolve(CATALOGUE[ReportKey.EXPORT_REGISTER], bare)
    assert register.column("realised") is None
    assert register.column("certificate_number") is None
    assert register.filter("realisation") is None
    assert register.group("realisation") is None
    india = resolve(CATALOGUE[ReportKey.EXPORT_REGISTER], IN_TERMS)
    number = india.column("declaration_number")
    assert number is not None
    assert number.title == "Shipping bill number"
    port = india.column("port")
    assert port is not None
    assert port.title == "Port code"
    claims = resolve(CATALOGUE[ReportKey.INCENTIVES_PENDING], IN_TERMS)
    programme = claims.column("programme")
    assert programme is not None
    assert programme.options == {
        "RODTEP": "RoDTEP",
        "IGST_REFUND": "IGST refund",
    }
    flt = claims.filter("programme")
    assert flt is not None
    assert flt.options == programme.options


def test_hidden_columns_take_filters_and_groups_with_them() -> None:
    book = visible(CATALOGUE[ReportKey.ORDER_BOOK], NONE)
    assert {"supplier", "unit_cost", "balance_cost", "margin_pct"}.isdisjoint(
        {c.key for c in book.columns}
    )
    assert book.filter("supplier_id") is None
    assert book.group("supplier") is None
    assert visible(CATALOGUE[ReportKey.ORDER_BOOK], ALL).group("supplier") is not None
    # Month groups are computed columns: they stay for everyone.
    assert book.group("ship_month") is not None
    ageing = visible(CATALOGUE[ReportKey.RECEIVABLES_AGEING], Visibility(costs=True, amounts=False))
    assert all(c.sensitivity is Sensitivity.NONE for c in ageing.columns)
    assert ageing.column("bucket") is not None
    assert ageing.column("outstanding") is None


@pytest.mark.parametrize(
    ("vis", "allowed"),
    [
        (ALL, {Sensitivity.NONE, Sensitivity.COSTS, Sensitivity.AMOUNTS}),
        (NONE, {Sensitivity.NONE}),
        (Visibility(costs=True, amounts=False), {Sensitivity.NONE, Sensitivity.COSTS}),
    ],
)
def test_visibility(vis: Visibility, allowed: set[Sensitivity]) -> None:
    assert {s for s in Sensitivity if vis.allows(s)} == allowed


# ---------------------------------------------------------------- parsing

BOOK = CATALOGUE[ReportKey.ORDER_BOOK]


def test_filters_are_typed_and_empty_values_dropped() -> None:
    cid = uuid.uuid4()
    parsed = parse_filters(
        BOOK,
        {
            "customer_id": str(cid),
            "currency": "usd",
            "order_status": ["confirmed", "confirmed", "partially_shipped"],
            "latest_ship_date": {"from": "2026-11-01"},
            "late_only": True,
            "q": "  SO-26  ",
            "product_id": None,
        },
    )
    assert parsed == {
        "customer_id": cid,
        "currency": "USD",
        "order_status": ("confirmed", "partially_shipped"),
        "latest_ship_date": DateRange(date(2026, 11, 1), None),
        "late_only": True,
        "q": "SO-26",
    }
    assert parse_filters(BOOK, {"late_only": False, "q": "", "order_status": []}) == {}


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ({"planet": "mars"}, "unknown_filter"),
        ({"customer_id": "not-a-uuid"}, "invalid_filter"),
        ({"currency": "US"}, "invalid_filter"),
        ({"currency": 840}, "invalid_filter"),
        ({"order_status": ["shipped"]}, "invalid_filter"),
        ({"order_status": [1]}, "invalid_filter"),
        ({"order_status": ["confirmed"] * 51}, "invalid_filter"),
        ({"late_only": "true"}, "invalid_filter"),
        ({"q": "x" * 201}, "invalid_filter"),
        ({"q": 5}, "invalid_filter"),
        ({"latest_ship_date": "2026-11-01"}, "invalid_filter"),
        ({"latest_ship_date": {"from": "yesterday"}}, "invalid_filter"),
        ({"latest_ship_date": {"from": "2026-11-02", "to": "2026-11-01"}}, "invalid_filter"),
        ({"latest_ship_date": {"start": "2026-11-01"}}, "invalid_filter"),
    ],
)
def test_bad_filters_are_422_with_a_code(raw: dict[str, object], code: str) -> None:
    with pytest.raises(ValidationFailedError) as caught:
        parse_filters(BOOK, raw)
    assert caught.value.details["code"] == code


def test_port_and_country_filters() -> None:
    register = CATALOGUE[ReportKey.SHIPMENT_REGISTER]
    assert parse_filters(register, {"pol": " innsa ", "destination_country": "de"}) == {
        "pol": "INNSA",
        "destination_country": "DE",
    }
    for bad in ({"pol": "IN NSA ; DROP"}, {"destination_country": "DEU"}):
        with pytest.raises(ValidationFailedError):
            parse_filters(register, bad)


def test_rate_source_is_a_parameter_with_one_value() -> None:
    ageing = CATALOGUE[ReportKey.RECEIVABLES_AGEING]
    assert parse_filters(ageing, {"rate_source": "bank"}) == {"rate_source": ("bank",)}
    with pytest.raises(ValidationFailedError):
        parse_filters(ageing, {"rate_source": ["bank", "manual"]})


def test_decode_filters() -> None:
    assert decode_filters(None) == {}
    assert decode_filters("  ") == {}
    assert decode_filters('{"a": 1}') == {"a": 1}
    for raw, code in (
        ("[]", "not_json"),
        ("{", "not_json"),
        ("x" * (REPORT_FILTERS_MAX_BYTES + 1), "too_large"),
    ):
        with pytest.raises(ValidationFailedError) as caught:
            decode_filters(raw)
        assert caught.value.details["code"] == code


def test_group_and_sort() -> None:
    assert parse_group(BOOK, None) is None
    group = parse_group(BOOK, "customer")
    assert group is not None
    assert group.column == "customer_id"
    with pytest.raises(ValidationFailedError):
        parse_group(BOOK, "planet")
    assert parse_sort(BOOK, None) == Sort("latest_ship_date")
    assert parse_sort(BOOK, "-balance_value") == Sort("balance_value", descending=True)
    assert str(Sort("balance_value", descending=True)) == "-balance_value"
    for bad in ("unconverted_units", "-planet", "supplier_id"):
        with pytest.raises(ValidationFailedError):
            parse_sort(BOOK, bad)


def test_default_sort_falls_back_when_its_column_is_hidden() -> None:
    ageing = visible(CATALOGUE[ReportKey.RECEIVABLES_AGEING], NONE)
    assert parse_sort(ageing, None) == Sort("due_date")
    claims = visible(resolve(CATALOGUE[ReportKey.INCENTIVES_PENDING], IN_TERMS), NONE)
    assert parse_sort(claims, None).column == "claim_deadline"


def test_request_round_trips_its_filters() -> None:
    cid = uuid.uuid4()
    request = parse_request(
        BOOK,
        {"customer_id": str(cid), "latest_ship_date": {"to": "2026-12-31"}, "late_only": True},
        "customer",
        "-days_late",
    )
    stored = request.filters_json()
    assert stored == {
        "customer_id": str(cid),
        "late_only": True,
        "latest_ship_date": {"to": "2026-12-31"},
    }
    again = parse_request(BOOK, stored, "customer", "-days_late")
    assert again.filters == request.filters
    assert request.parameter("late_only") is True


def test_report_pages() -> None:
    for key in ReportKey:
        page = page_of(key)
        assert report_of_page(page) is key
        assert ViewPage(page).value == page
    assert report_of_page("shipments") is None
    assert report_of_page("report:unknown") is None


def test_requirements_enum_covers_the_catalogue() -> None:
    assert {r.requires for r in CATALOGUE.values()} == {
        None,
        ReportRequirement.REALISATION,
        ReportRequirement.INCENTIVES,
    }
