"""Every built-in template, the core document set included, becomes a real PDF through WeasyPrint
and the PDF says what the HTML said (ADR 0052, 0124). Skipped without Pango (`make test` sets
the library path on macOS)."""

from __future__ import annotations

import pypdfium2 as pdfium
import pytest

from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.core.compose_constants import ComposeDocType
from app.services.compose.context import build_view
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

pytestmark = pytest.mark.skipif(
    not weasyprint_available(),
    reason="WeasyPrint needs Pango system libraries (macOS: DYLD_FALLBACK_LIBRARY_PATH)",
)

# What each document's first page must say, word for word.
EXPECTED: dict[ComposeDocType, tuple[str, ...]] = {
    ComposeDocType.BC: (
        "BENEFICIARY'S CERTIFICATE",
        "WE HEREBY CERTIFY THAT ONE SET OF NON-NEGOTIABLE DOCUMENTS",
        "SYNLC0001",
        "INV/26-27/0001",
    ),
    ComposeDocType.SHIPPING_ADVICE: (
        "SHIPMENT ADVICE",
        "SYNTHETIC STAR",
        "SYNBL0000001",
        "MSKU1234565",
        "22,450.00",
    ),
    ComposeDocType.CI: (
        "COMMERCIAL INVOICE",
        "We declare that this invoice shows the actual price",
        "20,000.00",
    ),
    ComposeDocType.DRAFT: ("BILL OF EXCHANGE", "FIRST of Exchange"),
    ComposeDocType.LC_COVER: ("PRESENTATION OF DOCUMENTS", "Bill of exchange"),
}


def _text(data: bytes) -> str:
    doc = pdfium.PdfDocument(data)
    try:
        return " ".join(
            " ".join(doc[i].get_textpage().get_text_range().split()) for i in range(len(doc))
        )
    finally:
        doc.close()


@pytest.mark.parametrize("doc_type", list(ComposeDocType))
async def test_every_builtin_renders_a_real_pdf(doc_type: ComposeDocType) -> None:
    ctx = sample_context(doc_type)
    html = render(builtin(doc_type).source, build_view(ctx))
    out = await WeasyPrintRenderer().render(html)
    assert out.is_pdf
    assert out.data.startswith(b"%PDF-")
    text = _text(out.data)
    assert ctx.doc_number in text
    for expected in EXPECTED.get(doc_type, ()):
        assert expected in text, (doc_type, expected)
    assert "Page 1 of" in text
