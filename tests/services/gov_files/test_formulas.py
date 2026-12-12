"""Generated spreadsheet files never carry live formulas (OWASP CSV injection, ADR 0396)."""

from __future__ import annotations

import csv
import io

from openpyxl import Workbook, load_workbook

from app.packs.gov_files import GovFileFormat
from app.services.gov_files.service import neutral_cell, neutralise_formulas


def test_formula_cells_are_neutralised() -> None:
    for risky in ("=1+2", "+cmd|' /C calc'!A0", "-2+3", "@SUM(A1)", "\tx", "\rx"):
        assert neutral_cell(risky) == f"'{risky}"
    for safe in ("-12.50", "+7", "42", "ACME Ltd", ""):
        assert neutral_cell(safe) == safe

    data = b'invoice_no,buyer,amount\r\nEXP-1,=HYPERLINK("http://x"),-12.50\r\n'
    out = neutralise_formulas(GovFileFormat.CSV, data)
    rows = list(csv.reader(io.StringIO(out.decode())))
    assert rows == [
        ["invoice_no", "buyer", "amount"],
        ["EXP-1", '\'=HYPERLINK("http://x")', "-12.50"],
    ]

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["@cmd", "fine", 12.5])
    raw = io.BytesIO()
    book.save(raw)
    cleaned = load_workbook(io.BytesIO(neutralise_formulas(GovFileFormat.XLSX, raw.getvalue())))
    first = cleaned.worksheets[0]
    assert [c.value for c in first[1]] == ["'@cmd", "fine", 12.5]

    assert neutralise_formulas(GovFileFormat.JSON, b'{"a": "=1"}') == b'{"a": "=1"}'
