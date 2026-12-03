"""Arabic documents become real PDFs: shaped (joined), right to left, numbers kept left to right
(ticket #141). Needs Pango (skipped without it; `make test` sets the library path on macOS).

Arabic is extracted back from the PDF in logical order (the font's glyph map is what makes that
work: the first vendored font, Noto Naskh Arabic, produced garbage on extraction, so Amiri is
used). Shaping and direction are proven on the real CI render (embedded fonts, word order on the
page) and on a small hand-built page (ink widths, joined against isolated forms).
"""

from __future__ import annotations

import ctypes
import unicodedata
from typing import Any

import httpx
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
import pytest

from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.core.compose_constants import ComposeDocType
from app.services.compose import labels as catalog
from app.services.compose.context import build_view
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context
from tests.integration.compose.support import GENERATED, generate, get, world
from tests.integration.conftest import Workspace

API = "/api/v1"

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


def _font_names(data: bytes) -> set[str]:
    """PostScript names of the fonts used on page 1 (subset prefix removed)."""
    doc = pdfium.PdfDocument(data)
    names: set[str] = set()
    try:
        for obj in doc[0].get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_TEXT]):
            font = pdfium_raw.FPDFTextObj_GetFont(obj.raw)
            size = pdfium_raw.FPDFFont_GetBaseFontName(font, None, 0)
            buf = ctypes.create_string_buffer(size)
            pdfium_raw.FPDFFont_GetBaseFontName(font, buf, size)
            names.add(buf.value.decode().split("+", 1)[-1])
    finally:
        doc.close()
    return names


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
        '@page{size:A5;margin:10mm}body{font-family:"Noto Sans","Amiri";'
        f"font-size:20pt}}</style><body>{body}</body></html>"
    )


def _char_x(data: bytes, needle: str, offset: int = 0) -> float:
    doc = pdfium.PdfDocument(data)
    try:
        page = doc[0].get_textpage()
        index = page.get_text_range().index(needle)
        return float(page.get_charbox(index + offset)[0])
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
    # The vendored fonts, not a system fallback, are what is embedded.
    fonts = _font_names(data)
    assert {"Amiri", "Amiri-Bold"} <= fonts
    assert any(name.startswith("Noto-Sans") for name in fonts)
    assert not any("DejaVu" in name for name in fonts)


async def test_the_rendered_ci_shapes_and_orders_the_arabic_heading() -> None:
    data = await _pdf(_render_ci_ar())
    heading = catalog.labels("ar")["ci"]["heading"]  # "فاتورة تجارية": invoice, then commercial
    first, second = heading.split(" ")
    # Right to left: the first word of the heading stands to the right of the second.
    assert _char_x(data, heading) > _char_x(data, heading, offset=len(first) + 1)
    # Joined letters: no stray space inside either word once extracted.
    flat = unicodedata.normalize("NFC", _text(data))
    assert first in flat
    assert second in flat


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


async def test_the_arabic_label_extracts_in_logical_order() -> None:
    label = catalog.labels("ar")["ci"]["heading"]
    data = await _pdf(_render_ci_ar())
    flat = unicodedata.normalize("NFC", _text(data))
    assert unicodedata.normalize("NFC", label) in flat


# ------------------------------------------------------------------ AC2


def _printed_left_to_right(data: bytes, needle: str) -> bool:
    """True when the characters of `needle` stand on page 1 from left to right in its order.

    pypdfium2 re-orders extracted text itself: next to Arabic it returns a hyphenated code such as
    "INV-26-0042" as "-26-0042INV" (checked with Arial, DejaVu Sans, Noto Sans and Amiri: the PDF
    is the same and the page shows the code correctly). So the order is read from where the
    characters are printed, not from the order extraction returns them in.
    """
    doc = pdfium.PdfDocument(data)
    try:
        page = doc[0].get_textpage()
        text = page.get_text_range()
        for start in range(len(text) - len(needle) + 1):
            window = text[start : start + len(needle)]
            if sorted(window) != sorted(needle):
                continue
            boxes = sorted(
                ((page.get_charbox(start + k)[0], window[k]) for k in range(len(needle))),
                key=lambda pair: pair[0],
            )
            if "".join(ch for _, ch in boxes) == needle:
                return True
        return False
    finally:
        doc.close()


async def test_the_real_ci_prints_its_document_number_left_to_right() -> None:
    view = build_view(sample_context(ComposeDocType.CI), language="ar")
    number = view["doc"]["number"]
    assert "-" in number  # a code the bidi algorithm would scramble without isolation
    data = await _pdf(_render_ci_ar())
    assert _printed_left_to_right(data, number)


async def test_the_same_arabic_ci_renders_to_identical_bytes() -> None:
    html = _render_ci_ar()
    assert await _pdf(html) == await _pdf(html)


async def test_a_number_and_an_amount_in_arabic_text_stay_left_to_right() -> None:
    view = build_view(sample_context(ComposeDocType.CI), language="ar")
    view["doc"]["number"] = "INV-26-0042"
    view["totals"]["amount"] = "20,000.00"
    html = render(PARAGRAPH, view, language="ar")
    assert "<bdi>INV-26-0042</bdi>" in html
    data = await _pdf(html)
    assert "20,000.00" in _text(data)  # an amount extracts as is
    assert _printed_left_to_right(data, "INV-26-0042")
    assert _printed_left_to_right(data, "20,000.00")


# ------------------------------------------- Arabic only where asked for, only for CI, PI, PL


async def test_a_buyer_in_arabic_still_gets_english_documents_unless_asked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    customer = await get(client, ws, f"{API}/parties/{w.customer}")
    r = await client.patch(
        f"{API}/parties/{w.customer}",
        json={"language": "ar"},
        headers={**ws.headers(), "If-Match": f'W/"{customer["version"]}"'},
    )
    assert r.status_code == 200, r.text
    sid = w.shipment["id"]
    for doc_type in ("CI", "SI"):
        gen = await generate(client, ws, doc_type, shipment_id=sid)
        assert gen["locale"] == "en", doc_type
        html = (await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())).text
        assert '<html lang="en">' in html
        assert "dir=" not in html
    asked = await generate(client, ws, "CI", shipment_id=sid, language="ar")
    assert asked["locale"] == "ar"
    html = (await client.get(f"{GENERATED}/{asked['id']}/html", headers=ws.headers())).text
    assert '<html lang="ar" dir="rtl">' in html
    refused = await generate(client, ws, "SI", shipment_id=sid, language="ar", code=422)
    assert refused["details"] == {"code": "language_unavailable", "available": ["en"]}


async def test_the_builtin_listing_offers_arabic_for_ci_pi_and_pl_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    listing = await get(client, ws, f"{API}/document-templates/builtin")
    offered = {b["document_type_code"]: b["languages"] for b in listing}
    assert {k for k, v in offered.items() if "ar" in v} == {"CI", "PI", "PL"}
