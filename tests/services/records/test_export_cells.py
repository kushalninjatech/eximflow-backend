"""Export cells and writers: exact values, UTC times, formula-safe text, CSV and XLSX output."""

from __future__ import annotations

import csv
import io
import tempfile
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.core.permissions import Permission
from app.core.record_constants import ExportFormat, ExportResource
from app.repositories.export import ExportRecord
from app.services.export_service import (
    REGISTRY,
    Column,
    ExportSpec,
    _Writer,
    cell,
    csv_text,
    register,
    safe_text,
)


@pytest.mark.parametrize("raw", ["=SUM(A1)", "+1", "-2", "@cmd", "\tx", "\rx"])
def test_formula_like_text_is_neutralised(raw: str) -> None:
    assert safe_text(raw) == "'" + raw
    assert cell(raw) == "'" + raw


def test_cells_are_exact_and_readable() -> None:
    assert cell(None) is None
    assert cell(True) == "Yes"
    assert cell(False) == "No"
    assert cell(Decimal("1250.5000")) == Decimal("1250.5000")
    assert cell(7) == 7
    ist = timezone(timedelta(hours=5, minutes=30))
    assert cell(datetime(2026, 12, 1, 15, 30, tzinfo=ist)) == datetime(
        2026, 12, 1, 10, 0, tzinfo=UTC
    ).replace(tzinfo=None)
    assert cell(date(2026, 1, 2)) == date(2026, 1, 2)
    uid = uuid.uuid4()
    assert cell(uid) == str(uid)
    assert cell(["customer", "=x"]) == "customer; =x"
    assert cell(["=x"]) == "'=x"


def test_csv_text() -> None:
    assert csv_text(None) == ""
    assert csv_text(Decimal("1E+2")) == "100"
    assert (
        csv_text(datetime(2026, 12, 1, 10, 0, tzinfo=UTC).replace(tzinfo=None))
        == "2026-12-01 10:00:00Z"
    )
    assert csv_text(date(2026, 12, 1)) == "2026-12-01"


def _rows() -> list[list[object]]:
    return [["ACE-1", Decimal("1.5000"), date(2026, 1, 2)], ["'=bad", None, None]]


def test_csv_writer_streams_rows_with_a_bom() -> None:
    with tempfile.SpooledTemporaryFile() as spool:
        writer = _Writer(ExportFormat.CSV, spool, ["SKU", "Price", "Date"])
        writer.rows(_rows())  # type: ignore[arg-type]
        writer.close()
        spool.seek(0)
        raw = spool.read()
    assert raw.startswith("﻿".encode())
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows == [["SKU", "Price", "Date"], ["ACE-1", "1.5000", "2026-01-02"], ["'=bad", "", ""]]


def test_xlsx_writer_writes_a_workbook() -> None:
    with tempfile.SpooledTemporaryFile() as spool:
        writer = _Writer(ExportFormat.XLSX, spool, ["SKU", "Price", "Date"])
        writer.rows(_rows())  # type: ignore[arg-type]
        writer.close()
        spool.seek(0)
        book = load_workbook(io.BytesIO(spool.read()))
    values = [list(r) for r in book.active.iter_rows(values_only=True)]  # type: ignore[union-attr]
    assert values[0] == ["SKU", "Price", "Date"]
    assert values[1][0] == "ACE-1"
    assert Decimal(str(values[1][1])) == Decimal("1.5")
    assert values[2][0] == "'=bad"


def test_registry_has_the_starting_resources_with_valid_defaults() -> None:
    # Every list resource is registered; reports export through the report engine (ADR 0111).
    assert set(REGISTRY) == set(ExportResource) - {ExportResource.REPORT}
    for spec in REGISTRY.values():
        assert spec.defaults
        assert all(spec.column(k) is not None for k in spec.defaults)
        keys = [c.key for c in spec.columns]
        assert len(keys) == len(set(keys))
        # Cost and margin columns exist only as optional columns gated by the caller's field
        # policy (ADR 0145): never a default, always naming their class and resource.
        for column in spec.columns:
            if column.key in {"cost_total", "margin_amount", "margin_pct"}:
                assert not column.default
                assert column.field_class is not None
                assert column.resource is not None
    assert REGISTRY[ExportResource.INVOICES].permission is Permission.FINANCE_READ


def test_resources_are_pluggable() -> None:
    original = REGISTRY[ExportResource.PARTIES]
    try:
        register(
            ExportSpec(
                ExportResource.PARTIES,
                Permission.MASTER_READ,
                (Column("legal_name", lambda r: r.row.upper()),),
                frozenset(),
            )
        )
        spec = REGISTRY[ExportResource.PARTIES]
        col = spec.column("legal_name")
        assert col is not None
        assert col.read(ExportRecord("acme")) == "ACME"
        assert col.label == "Legal name"
    finally:
        register(original)


def test_datetime_cells_are_naive_utc_for_spreadsheets() -> None:
    value = cell(datetime(2026, 12, 1, 10, tzinfo=UTC))
    assert isinstance(value, datetime)
    assert value.tzinfo is None
