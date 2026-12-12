"""The licences report's catalogue entry and pack gating (#314, ADR 0394), without a database:
offered only where the workspace's pack defines duty-relief programmes, with that pack's
programmes as the `type` options; the SQL source selects every column the catalogue names."""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.core.report_constants import ColumnType, ReportKey
from app.core.reports import CATALOGUE, PackTerms, available, resolve
from app.packs.base import ProgrammeKind
from app.packs.registry import get_pack, list_packs
from app.repositories.reports.context import ReportSqlContext
from app.repositories.reports.sources import SOURCES
from app.services.report_service import pack_terms

LICENCES = CATALOGUE[ReportKey.LICENCES]


def _relief(code: str | None) -> set[str]:
    return {p.code for p in get_pack(code).incentive_programs if p.kind is ProgrammeKind.RELIEF}


def test_offered_only_where_the_pack_defines_licence_programmes() -> None:
    for code in ("IN", "DE", "AE", "US"):
        terms = pack_terms(get_pack(code))
        assert available(LICENCES, terms), code
        shown = resolve(LICENCES, terms)
        type_column = shown.column("type")
        type_filter = shown.filter("type")
        assert type_column is not None
        assert type_filter is not None
        assert set(type_column.options or {}) == _relief(code) != set()
        assert set(type_filter.options or {}) == _relief(code)
    for code in ("GB", None):
        assert not _relief(code)
        assert not available(LICENCES, pack_terms(get_pack(code))), code
    # Terms not built from a pack: relief programmes follow incentives.
    assert available(LICENCES, PackTerms(incentives=True))
    assert not available(LICENCES, PackTerms())
    assert not available(LICENCES, PackTerms(incentives=True, licence_programmes={}))


def test_india_lists_advance_authorisation_and_epcg() -> None:
    options = resolve(LICENCES, pack_terms(get_pack("IN"))).column("type")
    assert options is not None
    assert options.options is not None
    assert {"ADVANCE_AUTHORISATION", "EPCG"} <= set(options.options)


def test_catalogue_options_are_every_packs_relief_programmes() -> None:
    every = {
        p.code
        for pack in list_packs()
        for p in pack.incentive_programs
        if p.kind is ProgrammeKind.RELIEF
    }
    column = LICENCES.column("type")
    assert column is not None
    assert set(column.options or {}) == every


def test_contract_columns_and_source() -> None:
    assert LICENCES.screen == "RPT-14"
    assert [c.key for c in LICENCES.columns] == [
        "licence",
        "type",
        "issued",
        "eo_required_base",
        "eo_fulfilled_base",
        "eo_balance_base",
        "fulfilled",
        "eo_deadline",
        "status",
    ]
    for key in ("eo_required_base", "eo_fulfilled_base", "eo_balance_base"):
        column = LICENCES.column(key)
        assert column is not None
        assert column.base_currency
        assert column.summable
        assert column.strict_total
    fulfilled = LICENCES.column("fulfilled")
    assert fulfilled is not None
    assert fulfilled.type is ColumnType.PERCENT
    status = LICENCES.column("status")
    assert status is not None
    assert set(status.options or {}) == {
        "active",
        "obligation_fulfilled",
        "closure_applied",
        "closed",
        "expired",
    }
    ctx = ReportSqlContext(
        today=date(2026, 12, 1),
        now=datetime(2026, 12, 1, tzinfo=UTC),
        time_zone="UTC",
        base_currency="INR",
        base_digits=2,
    )
    selected = set(SOURCES[ReportKey.LICENCES](ctx).selected_columns.keys())
    needed = {c.key for c in LICENCES.columns} | {"row_id", "licence_id"}
    needed |= {c.exact_column for c in LICENCES.columns if c.exact_column}
    assert needed <= selected
