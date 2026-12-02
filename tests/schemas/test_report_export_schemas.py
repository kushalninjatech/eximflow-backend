"""`POST /exports` names a list or a report (ADR 0111): reports take group_by, sort and PDF;
lists keep their strict filters."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.record_constants import ExportFormat, ExportResource
from app.core.report_constants import ReportKey
from app.schemas.export import ExportCreate


def test_a_report_export() -> None:
    e = ExportCreate.model_validate(
        {
            "report": "order-book",
            "format": "pdf",
            "filters": {"customer_id": "x", "anything": [1, 2]},
            "group_by": "customer",
            "sort": "-balance_value",
        }
    )
    assert (e.resource, e.report, e.format) == (
        ExportResource.REPORT,
        ReportKey.ORDER_BOOK,
        ExportFormat.PDF,
    )
    # Report filters are checked by the report service against the catalogue.
    assert e.filters == {"customer_id": "x", "anything": [1, 2]}
    same = ExportCreate.model_validate({"report": "order-book", "resource": "report"})
    assert same.resource is ExportResource.REPORT


def test_a_list_export_keeps_its_filters() -> None:
    e = ExportCreate.model_validate({"resource": "parties", "filters": {"country": "IN"}})
    assert e.list_filters().country == "IN"
    assert e.report is None


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"resource": "report"},
        {"report": "order-book", "resource": "parties"},
        {"report": "profit-and-loss"},
        {"resource": "parties", "format": "pdf"},
        {"resource": "parties", "group_by": "country"},
        {"resource": "parties", "sort": "legal_name"},
        {"resource": "parties", "filters": {"bogus": 1}},
        {"report": "order-book", "group_by": "Customer"},
        {"report": "order-book", "sort": "--x"},
    ],
)
def test_invalid_bodies(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ExportCreate.model_validate(bad)
