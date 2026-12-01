"""The PDFium renderer on small synthetic PDFs and images, and the fake."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from app.clients.rendering.base import RenderedPage, RenderError, RenderLimits
from app.clients.rendering.fake import BROKEN_MARKER, FakeRenderer
from app.clients.rendering.pdfium import PdfiumRenderer
from app.core.evidence import WordBox, find_evidence
from app.core.files import JPEG, PDF, PNG, TIFF
from tests.synthetic_documents import BL_LINES, image, pdf, scanned_pdf

LIMITS = RenderLimits(dpi=72, max_px=2000, max_pages=10)


async def render(data: bytes, mime: str = PDF, limits: RenderLimits = LIMITS) -> list[RenderedPage]:
    return [p async for p in PdfiumRenderer().render_pages(data, mime, limits)]


def png_size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as im:
        assert im.format == "PNG"
        return im.size


async def test_each_pdf_page_becomes_a_png() -> None:
    pages = await render(pdf([BL_LINES, ["Page two"], ["Page three"]]))
    assert [p.number for p in pages] == [1, 2, 3]
    for page in pages:
        assert png_size(page.png) == (page.width, page.height)
        assert page.width in (595, 596)  # A4 (595.28 x 841.89 pt) at 72 dpi
        assert page.height == 842


async def test_dpi_scales_the_image() -> None:
    (page,) = await render(pdf(), limits=RenderLimits(dpi=144, max_px=5000, max_pages=5))
    assert page.width in (1190, 1191)
    assert page.height in (1683, 1684)


async def test_longest_side_is_capped() -> None:
    (page,) = await render(pdf(), limits=RenderLimits(dpi=600, max_px=1000, max_pages=5))
    assert max(page.width, page.height) <= 1000


async def test_text_layer_becomes_word_boxes_in_reading_order() -> None:
    (page,) = await render(pdf())
    texts = [w.text for w in page.words]
    assert texts[:4] == ["BILL", "OF", "LADING", "No."]
    assert "MEDU1234567" in texts
    assert page.has_text_layer
    lines = [w.line for w in page.words]
    assert lines == sorted(lines)
    assert lines[-1] == len(BL_LINES) - 1


async def test_word_boxes_are_normalised_top_left() -> None:
    (page,) = await render(pdf())
    for w in page.words:
        assert 0 <= w.x0 < w.x1 <= 1
        assert 0 <= w.y0 < w.y1 <= 1
    first = page.words[0]
    # Drawn at x=72pt on a 595pt page, near the top.
    assert first.x0 == pytest.approx(72 / 595.28, abs=0.01)
    assert first.y0 < 0.1


async def test_evidence_matches_on_rendered_words() -> None:
    (page,) = await render(pdf())
    match = find_evidence("Rhein Chemie Synthetic GmbH", page.words)
    assert match is not None
    assert [page.words[i].text for i in match.word_indices] == [
        "Rhein",
        "Chemie",
        "Synthetic",
        "GmbH",
    ]
    assert find_evidence("Rhein Chemie Synthetic AG", page.words) is None


async def test_page_without_text_has_no_words() -> None:
    (page,) = await render(scanned_pdf())
    assert page.words == ()
    assert not page.has_text_layer


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
async def test_rotated_pages_map_words_onto_the_rendered_image(rotation: int) -> None:
    # reportlab swaps the media box of a rotated page, so draw where both layouts have room.
    (page,) = await render(
        pdf([["TOPLEFT"]], pagesize=(400, 600), rotation=rotation, start_y=300, font_size=20)
    )
    (word,) = page.words
    image_px = Image.open(io.BytesIO(page.png)).convert("L")
    # The darkest pixels (the glyphs) lie inside the word box.
    dark = [
        (x, y)
        for x in range(image_px.width)
        for y in range(image_px.height)
        if image_px.getpixel((x, y)) < 128  # type: ignore[operator]
    ]
    assert dark
    xs = [x / image_px.width for x, _ in dark]
    ys = [y / image_px.height for _, y in dark]
    tol = 0.02
    assert word.x0 - tol <= min(xs)
    assert max(xs) <= word.x1 + tol
    assert word.y0 - tol <= min(ys)
    assert max(ys) <= word.y1 + tol


async def test_columns_without_spaces_split_into_words() -> None:
    import io as _io

    from reportlab.pdfgen import canvas

    buf = _io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(400, 200))
    c.drawString(20, 150, "Qty")
    c.drawString(200, 150, "1200")  # same baseline, far right, no space character between
    c.showPage()
    c.save()
    (page,) = await render(buf.getvalue())
    assert [w.text for w in page.words] == ["Qty", "1200"]
    assert {w.line for w in page.words} == {0}


async def test_too_many_pages_is_refused() -> None:
    with pytest.raises(RenderError, match="limit is 2"):
        await render(pdf([["a"], ["b"], ["c"]]), limits=RenderLimits(72, 2000, 2))


@pytest.mark.parametrize("data", [b"%PDF-1.7 not really a pdf", b"%PDF-"])
async def test_corrupt_pdf_is_refused_with_a_safe_message(data: bytes) -> None:
    with pytest.raises(RenderError, match="couldn't read"):
        await render(data)


async def test_password_protected_pdf_is_refused() -> None:
    with pytest.raises(RenderError, match="password"):
        await render(pdf(password="synthetic-secret"))


@pytest.mark.parametrize(("fmt", "mime"), [("PNG", PNG), ("JPEG", JPEG), ("TIFF", TIFF)])
async def test_images_become_single_pages(fmt: str, mime: str) -> None:
    (page,) = await render(image(fmt), mime)
    assert (page.width, page.height) == (120, 80)
    assert png_size(page.png) == (120, 80)
    assert page.words == ()


async def test_multi_frame_tiff_becomes_one_page_per_frame() -> None:
    pages = await render(image("TIFF", frames=3), TIFF)
    assert [p.number for p in pages] == [1, 2, 3]


async def test_tiff_with_too_many_frames_is_refused() -> None:
    with pytest.raises(RenderError, match="limit is 2"):
        await render(image("TIFF", frames=3), TIFF, RenderLimits(72, 2000, 2))


async def test_large_image_is_downscaled() -> None:
    (page,) = await render(image("PNG", size=(3000, 1500)), PNG, RenderLimits(72, 1000, 5))
    assert (page.width, page.height) == (1000, 500)


async def test_cmyk_and_palette_images_are_converted() -> None:
    buf = io.BytesIO()
    Image.new("CMYK", (10, 10)).save(buf, format="JPEG")
    (page,) = await render(buf.getvalue(), JPEG)
    with Image.open(io.BytesIO(page.png)) as im:
        assert im.mode == "RGB"


async def test_garbage_image_is_refused() -> None:
    with pytest.raises(RenderError):
        await render(b"\x89PNG\r\n\x1a\nnot an image", PNG)


async def test_unsupported_mime_is_refused() -> None:
    with pytest.raises(RenderError):
        await render(b"hello", "text/plain")


async def test_fake_renderer_scripts_pages_and_failures() -> None:
    words = {1: [WordBox("A", 0.1, 0.1, 0.2, 0.2)]}
    fake = FakeRenderer(pages=2, words=words)
    pages = [p async for p in fake.render_pages(b"x", PDF, LIMITS)]
    assert [p.number for p in pages] == [1, 2]
    assert pages[0].words == tuple(words[1])
    assert fake.calls == 1
    with pytest.raises(RenderError):
        [p async for p in fake.render_pages(BROKEN_MARKER, PDF, LIMITS)]
    with pytest.raises(RenderError):
        [p async for p in FakeRenderer(pages=11).render_pages(b"x", PDF, LIMITS)]
