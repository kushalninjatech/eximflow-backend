"""Reading uploaded spreadsheets: formats, encodings, limits."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest
from openpyxl import Workbook

from app.services.imports.tabular import TabularError, cell_text, read_table

LIMITS = {"max_bytes": 1024 * 1024, "max_rows": 100, "max_columns": 10}


def xlsx(rows: list[list[object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_reads_xlsx_with_blank_leading_rows_and_types() -> None:
    data = xlsx(
        [
            [],
            ["Company", "Days", "Since", None],
            ["Acme", 30, datetime(2026, 1, 5, tzinfo=UTC).replace(tzinfo=None), None],
            [None, None, None, None],
            ["Beta", 45.5, None, None],
        ]
    )
    table = read_table("p.xlsx", data, **LIMITS)
    assert table.headers == ("Company", "Days", "Since")
    assert [r.number for r in table.rows] == [3, 5]
    assert table.rows[0].cells == ("Acme", "30", "2026-01-05")
    assert table.rows[1].cells == ("Beta", "45.5", None)
    assert table.column(0) == ["Acme", "Beta"]


def test_blank_header_cells_get_a_name() -> None:
    table = read_table("p.xlsx", xlsx([["A", None, "C"], ["1", "2", "3"]]), **LIMITS)
    assert table.headers == ("A", "Column 2", "C")


@pytest.mark.parametrize(
    ("text", "encoding"),
    [
        ("Company,Country\nAcme,DE\n", "utf-8"),
        ("﻿Company;Country\nAcme;DE\n", "utf-8"),
        ("Company\tCountry\nAcme\tDE\n", "utf-8"),
        ("Company,Country\nAcmé,DE\n", "cp1252"),
        ("Company,Country\nAcme,DE\n", "utf-16"),
    ],
)
def test_reads_csv_variants(text: str, encoding: str) -> None:
    table = read_table("p.csv", text.encode(encoding), **LIMITS)
    assert table.headers == ("Company", "Country")
    assert table.rows[0].cells[1] == "DE"
    assert table.rows[0].cells[0] is not None
    assert table.rows[0].cells[0].startswith("Acm")


@pytest.mark.parametrize(
    ("filename", "data", "code"),
    [
        ("p.xls", b"\xd0\xcf\x11\xe0", "unsupported_type"),
        ("p.xlsm", b"PK\x03\x04", "unsupported_type"),
        ("p.pdf", b"%PDF", "unsupported_type"),
        ("p.csv", b"PK\x03\x04rest", "unsupported_type"),
        ("p.xlsx", b"not a zip", "unreadable"),
        ("p.xlsx", b"PK\x03\x04garbage", "unreadable"),
        ("p.csv", b"", "empty"),
        ("p.csv", b"Company\n", "empty"),
        ("p.csv", b"\n\n", "empty"),
    ],
)
def test_bad_files(filename: str, data: bytes, code: str) -> None:
    with pytest.raises(TabularError) as exc:
        read_table(filename, data, **LIMITS)
    assert exc.value.code == code


def test_size_limit() -> None:
    with pytest.raises(TabularError) as exc:
        read_table("p.csv", b"a\n" + b"x\n" * 10, max_bytes=5, max_rows=100, max_columns=5)
    assert exc.value.code == "too_large"
    assert exc.value.params == {"limit_mb": 0}


def test_row_limit() -> None:
    data = ("h\n" + "".join(f"r{i}\n" for i in range(101))).encode()
    with pytest.raises(TabularError) as exc:
        read_table("p.csv", data, **LIMITS)
    assert exc.value.code == "too_many_rows"


def test_column_limit() -> None:
    data = (",".join(f"c{i}" for i in range(11)) + "\n" + ",".join("x" * 11) + "\n").encode()
    with pytest.raises(TabularError) as exc:
        read_table("p.csv", data, **LIMITS)
    assert exc.value.code == "too_many_columns"


@pytest.mark.parametrize(
    ("value", "text"),
    [(None, None), ("  ", None), (True, "yes"), (3.0, "3"), (2.5, "2.5"), ("x" * 3000, "x" * 2000)],
)
def test_cell_text(value: object, text: str | None) -> None:
    assert cell_text(value) == text
