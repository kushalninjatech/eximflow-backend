"""The deletion request's retention summary (ADR 0282): one line per document type."""

from __future__ import annotations

from datetime import date

from app.repositories.data_rights import RetentionSummaryRow
from app.services.data_rights_service import retention_summary


def test_one_line_per_type_with_the_basis_kept_longest() -> None:
    rows = [
        RetentionSummaryRow("CI", "IN:BOOKS_OF_ACCOUNT", 120, date(2035, 3, 31), False),
        RetentionSummaryRow("CI", "IN:GST_RECORDS", 3, date(2036, 3, 31), True),
        RetentionSummaryRow("BL", "default", 4, date(2036, 12, 31), False),
    ]
    got = [item.model_dump() for item in retention_summary(rows)]
    assert got == [
        {
            "document_type": "BL",
            "count": 4,
            "retain_until_max": date(2036, 12, 31),
            "basis": "default",
            "start_assumed": False,
        },
        {
            "document_type": "CI",
            "count": 123,
            "retain_until_max": date(2036, 3, 31),
            "basis": "IN:GST_RECORDS",
            "start_assumed": True,
        },
    ]


def test_nothing_kept_is_an_empty_summary() -> None:
    assert retention_summary([]) == []
