"""The LC register's catalogue entry (#295, ADR 0394): who may open it, its default filters and
labels that stay scoped to it."""

from __future__ import annotations

from app.core import copy
from app.core.constants import Role
from app.core.permissions import Permission, permissions_for
from app.core.report_constants import ReportKey
from app.core.reports import CATALOGUE, may_open, parse_request
from app.core.rules_constants import LCStatus

LC = CATALOGUE[ReportKey.LC]


def test_lc_needs_trade_or_finance_read() -> None:
    assert may_open(LC, {Permission.TRADE_READ})
    assert may_open(LC, {Permission.FINANCE_READ})
    assert not may_open(LC, {Permission.TENANT_READ, Permission.MASTER_READ})
    assert not may_open(LC, set())
    # Every built-in role has at least one of the two, so only a custom set is shut out.
    assert all(may_open(LC, permissions_for(r)) for r in Role)


def test_default_filters_hide_cancelled_unless_named() -> None:
    default = parse_request(LC, {}, None, None).filters["status"]
    assert LCStatus.CANCELLED.value not in default
    assert set(default) == {s.value for s in LCStatus} - {LCStatus.CANCELLED.value}
    named = parse_request(LC, {"status": [LCStatus.CANCELLED.value]}, None, None).filters
    assert named["status"] == (LCStatus.CANCELLED.value,)


def test_other_reports_have_no_default_filters() -> None:
    for key, report in CATALOGUE.items():
        if key is not ReportKey.LC:
            assert not report.default_filters
            assert parse_request(report, {}, None, None).filters == {}


def test_lc_labels_do_not_leak_into_shared_copy() -> None:
    assert LC.column("buyer") is not None
    assert LC.column("buyer").title == "Applicant"  # type: ignore[union-attr]
    assert "buyer" not in copy.REPORT_COLUMNS
    assert "bank" not in copy.REPORT_COLUMNS
    assert "expiry" not in copy.REPORT_FILTERS
