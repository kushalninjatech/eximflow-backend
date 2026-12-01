"""Word and Excel exports print the same values as the PDF (ADR 0052)."""

from __future__ import annotations

import io

import docx
import pytest
from openpyxl import load_workbook

from app.core.compose_constants import ComposeDocType
from app.services.compose import exports
from app.services.compose.context import build_view
from app.services.compose.sample import sample_context


def _docx_text(data: bytes) -> list[str]:
    doc = docx.Document(io.BytesIO(data))
    return [cell.text for table in doc.tables for row in table.rows for cell in row.cells]


@pytest.mark.parametrize("doc_type", [ComposeDocType.CI, ComposeDocType.PL])
def test_docx_holds_the_printed_values(doc_type: ComposeDocType) -> None:
    ctx = sample_context(doc_type)
    view = build_view(ctx)
    cells = _docx_text(exports.to_docx(ctx))
    assert ctx.doc_number in cells
    assert view["consignee"]["text"] in cells
    for line in view["lines"]:
        assert line["description"] in cells
        assert line["quantity"] in cells
    if doc_type is ComposeDocType.CI:
        assert view["totals"]["amount"] in cells
        assert view["lines"][0]["amount"] in cells
    else:
        assert view["totals"]["gross_weight_kg"] in cells


@pytest.mark.parametrize("doc_type", [ComposeDocType.CI, ComposeDocType.PL])
def test_xlsx_cells_are_exact_text(doc_type: ComposeDocType) -> None:
    ctx = sample_context(doc_type)
    view = build_view(ctx)
    wb = load_workbook(io.BytesIO(exports.to_xlsx(ctx)))
    ws = wb[doc_type.value]
    values = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
    assert all(not isinstance(v, float) for v in values)
    assert ctx.doc_number in values
    assert view["lines"][1]["quantity"] in values
    if doc_type is ComposeDocType.CI:
        assert "22,450.00" in values
    else:
        assert "19870.5" in values


def test_other_types_have_no_office_export() -> None:
    with pytest.raises(ValueError, match="no office export"):
        exports.to_docx(sample_context(ComposeDocType.SI))
    with pytest.raises(ValueError, match="no office export"):
        exports.to_xlsx(sample_context(ComposeDocType.VGM))
