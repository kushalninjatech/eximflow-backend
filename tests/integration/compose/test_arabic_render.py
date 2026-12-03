"""Arabic documents become real PDFs: shaped (joined), right to left, numbers kept left to right
(ticket #141). Needs Pango (skipped without it; `make test` sets the library path on macOS).

Known limit, WeasyPrint 70: for Arabic the PDF's text-extraction map (ToUnicode) is wrong, so
`pypdfium2` cannot read Arabic letters back (it returns control characters between some of them).
Latin text, digits and punctuation extract correctly. Shaping and order are therefore proven on
the rendered page itself (ink and character positions); the literal extraction check of the
Arabic label is kept as a strict xfail that starts failing the day WeasyPrint fixes it, so the
marker gets removed.
"""

from __future__ import annotations

import unicodedata
from typing import Any

import pypdfium2 as pdfium
import pytest

from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.core.compose_constants import ComposeDocType
from app.services.compose import labels as catalog
from app.services.compose.context import build_view
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

pytestmark = pytest.mark.skipif(
    not weasyprint_available(),
    reason="WeasyPrint needs Pango system libraries (macOS: DYLD_FALLBACK_LIBRARY_PATH)",
)

WORD = "فاتورة"  # "invoice"
# The ticket's example: Arabic text with a number and an amount that stay left to right.
PARAGRAPH = (
    '{% extends "_base.html" %}{% import "_macros.html" as m %}{% block body %}'
    '<p dir="rtl" lang="ar">{{ t.ci.heading }} <bdi>{{ doc.number }}</bdi> '
    "{{ t.ci.number }} <bdi>{{ totals.amount }}</bdi></p>{% endblock %}"
)


async def _pdf(html: str) -> bytes:
    return (await WeasyPrintRenderer().render(html)).data


def _text(data: bytes) -> str:
    doc = pdfium.PdfDocument(data)
    try:
        return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    finally:
        doc.close()


def _ink(data: bytes) -> tuple[int, int, int, int]:
    """Left, top, right, bottom pixel of everything printed on page 1 (a 2x raster)."""
    doc = pdfium.PdfDocument(data)
    try:
        pil = doc[0].render(scale=2).to_pil().convert("L")
    finally:
        doc.close()
    box = pil.point(lambda v: 255 if v < 160 else 0).getbbox()
    assert box is not None
    return box


def _page(body: str, direction: str = "rtl") -> str:
    from app.services.compose.context import _font_faces

    faces = "".join(
        f'@font-face{{font-family:"{f["family"]}";font-weight:{f["weight"]};src:url("{f["uri"]}")}}'
        for f in _font_faces()
    )
    return (
        f'<html lang="ar" dir="{direction}"><style>{faces}'
        '@page{size:A5;margin:10mm}body{font-family:"Noto Sans","Noto Naskh Arabic";'
        f"font-size:20pt}}</style><body>{body}</body></html>"
    )


def _char_x(data: bytes, needle: str) -> float:
    doc = pdfium.PdfDocument(data)
    try:
        page = doc[0].get_textpage()
        index = page.get_text_range().index(needle)
        return float(page.get_charbox(index)[0])
    finally:
        doc.close()


def _render_ci_ar(view_edit: dict[str, Any] | None = None) -> str:
    view = build_view(sample_context(ComposeDocType.CI), language="ar")
    view["doc"].update(view_edit or {})
    return render(builtin(ComposeDocType.CI).source, view, language="ar")


# ------------------------------------------------------------------ AC1


async def test_a_ci_in_arabic_is_a_pdf_in_the_embedded_arabic_font() -> None:
    data = await _pdf(_render_ci_ar())
    assert data.startswith(b"%PDF-")
    text = _text(data)
    # Latin data survives untouched next to the Arabic labels.
    assert "20,000.00" in text
    assert "22,450.00" in text
    assert "Synthetic Exports" in text
    assert "COMMERCIAL INVOICE" not in text
    assert "Page 1" not in text  # the footer is Arabic too


async def test_arabic_letters_are_joined_and_run_right_to_left() -> None:
    joined = await _pdf(_page(f"<p>{WORD}</p>"))
    # U+200C between the letters stops them joining: isolated forms are printed instead.
    split = await _pdf(_page("<p>" + "‌".join(WORD) + "</p>"))
    j, s = _ink(joined), _ink(split)
    assert j != s
    assert (j[2] - j[0]) < (s[2] - s[0])  # joined letters take less room than isolated ones
    # A right-to-left paragraph starts at the right margin, a left-to-right one at the left.
    left_to_right = await _pdf(_page(f"<p>{WORD}</p>", direction="ltr"))
    assert _ink(joined)[2] > _ink(left_to_right)[2]
    assert _ink(joined)[0] > _ink(left_to_right)[0]


async def test_logical_order_is_right_to_left_around_the_digits() -> None:
    body = f"<p>{WORD} <bdi>12345</bdi></p>"
    in_rtl = await _pdf(_page(body))
    in_ltr = await _pdf(_page(body, direction="ltr"))
    # The number comes after the word in logical order: it is the leftmost thing on the line when
    # the paragraph is right to left, and the rightmost when it is left to right.
    scale = 2  # `_ink` rasters at 2 px per point
    assert abs(_char_x(in_rtl, "12345") * scale - _ink(in_rtl)[0]) < 8
    assert _char_x(in_ltr, "12345") * scale > _ink(in_ltr)[0] + 60


@pytest.mark.xfail(
    strict=True,
    reason="WeasyPrint 70 writes an empty ToUnicode entry for most Arabic glyphs, so the letters "
    "cannot be extracted; remove this marker when it does",
)
async def test_the_arabic_label_extracts_in_logical_order() -> None:
    label = catalog.labels("ar")["ci"]["heading"]
    data = await _pdf(_render_ci_ar())
    flat = unicodedata.normalize("NFC", _text(data))
    assert unicodedata.normalize("NFC", label) in flat


# ------------------------------------------------------------------ AC2


async def test_a_number_and_an_amount_in_arabic_text_extract_left_to_right() -> None:
    view = build_view(sample_context(ComposeDocType.CI), language="ar")
    view["doc"]["number"] = "INV-26-0042"
    view["totals"]["amount"] = "20,000.00"
    html = render(PARAGRAPH, view, language="ar")
    assert "<bdi>INV-26-0042</bdi>" in html
    text = _text(await _pdf(html))
    assert "INV-26-0042" in text
    assert "20,000.00" in text
