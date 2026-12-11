"""Template from a sample (#662): Word and Excel samples as text blocks. Pure."""

from __future__ import annotations

import io
from datetime import date

import docx
import pytest
from openpyxl import Workbook

from app.services.template_sample_sources import (
    MAX_TEXT_CHARS,
    SampleBlock,
    SampleTooLongError,
    SampleUnreadableError,
    docx_blocks,
    xlsx_blocks,
)


def word_sample() -> bytes:
    doc = docx.Document()
    doc.add_paragraph("COMMERCIAL INVOICE")
    doc.add_paragraph("Invoice No.: ____")
    doc.add_paragraph("")
    table = doc.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2))
    table.cell(0, 0).text = "Goods"
    for col, text in enumerate(("Description of Goods", "H.S. Code", "Qty")):
        table.cell(1, col).text = text
    doc.add_paragraph("We declare that this invoice shows the actual price.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def excel_sample() -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws["A1"] = "PACKING LIST"
    ws.merge_cells("A1:D1")
    ws["A3"] = "Marks"
    ws["B3"] = "Net Wt (kg)"
    ws["C3"] = 12.5
    ws["D4"] = date(2026, 12, 9)
    wb.create_sheet("Second").append(["not read"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_docx_and_xlsx_become_text_blocks() -> None:
    assert docx_blocks(word_sample()) == [
        SampleBlock("para1", "COMMERCIAL INVOICE\nInvoice No.: ____"),
        SampleBlock("table1", "Goods\nDescription of Goods | H.S. Code | Qty"),
        SampleBlock("para2", "We declare that this invoice shows the actual price."),
    ]
    # The first sheet only; a merged range prints its top-left value once.
    assert xlsx_blocks(excel_sample()) == [
        SampleBlock(
            "sheet",
            "A1: PACKING LIST\nA3: Marks\nB3: Net Wt (kg)\nC3: 12.5\nD4: 2026-12-09",
        )
    ]


def test_unreadable_and_empty_files() -> None:
    with pytest.raises(SampleUnreadableError):
        docx_blocks(b"PK\x03\x04 not a real zip")
    with pytest.raises(SampleUnreadableError):
        xlsx_blocks(b"%PDF-1.7")
    empty = io.BytesIO()
    Workbook().save(empty)
    assert xlsx_blocks(empty.getvalue()) == []


def test_too_much_text_is_too_long() -> None:
    doc = docx.Document()
    for _ in range(MAX_TEXT_CHARS // 1000 + 2):
        doc.add_paragraph("x" * 1000)
    out = io.BytesIO()
    doc.save(out)
    with pytest.raises(SampleTooLongError):
        docx_blocks(out.getvalue())
