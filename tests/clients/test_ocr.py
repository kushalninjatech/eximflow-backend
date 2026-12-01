"""OCR port: Tesseract adapter (TSV parsing, missing binary, real engine when installed), the
fake and the factory."""

from __future__ import annotations

import io
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.clients.ocr import factory
from app.clients.ocr.base import OcrError, OcrPage, OcrUnavailableError, OcrWord
from app.clients.ocr.fake import FakeOcr
from app.clients.ocr.tesseract import MISSING, TesseractOcr, words_from_tsv
from app.core.config import get_settings
from app.core.exceptions import ConfigError

TSV = {
    "text": ["", "INVOICE", "No", "  ", "INV-7", "Total"],
    "conf": ["-1", "96.5", "88", "-1", "40", "x"],
    "left": [0, 100, 300, 0, 350, 100],
    "top": [0, 50, 50, 0, 50, 120],
    "width": [0, 150, 40, 0, 90, 80],
    "height": [0, 30, 30, 0, 30, 25],
    "block_num": [0, 1, 1, 1, 1, 2],
    "par_num": [0, 1, 1, 1, 1, 1],
    "line_num": [0, 1, 1, 1, 1, 1],
}


def test_tsv_words_are_normalised_and_numbered_by_line() -> None:
    words = words_from_tsv(TSV, 1000, 500)
    assert [w.text for w in words] == ["INVOICE", "No", "INV-7"]
    first = words[0]
    assert (first.x0, first.y0, first.x1, first.y1) == (0.1, 0.1, 0.25, 0.16)
    assert first.confidence == pytest.approx(0.965)
    assert {w.line for w in words} == {0}
    assert words[2].confidence == pytest.approx(0.4)


def test_tsv_boxes_are_clamped_to_the_image() -> None:
    data = {k: [v[1]] for k, v in TSV.items()}
    data["width"] = [5000]
    assert words_from_tsv(data, 1000, 500)[0].x1 == 1.0


def test_ocr_page_helpers() -> None:
    page = OcrPage(
        (OcrWord("A", 0, 0, 0.1, 0.1, 0, 0.5), OcrWord("B", 0.2, 0, 0.3, 0.1, 0, 1.0)), "x"
    )
    assert page.mean_confidence == 0.75
    assert [w.text for w in page.word_boxes] == ["A", "B"]
    assert OcrPage((), "x").mean_confidence == 0.0


async def test_missing_binary_is_a_clear_unavailable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import pytesseract

    monkeypatch.setattr(pytesseract.pytesseract, "tesseract_cmd", "/nonexistent/tesseract")
    with pytest.raises(OcrUnavailableError, match="tesseract binary was not found"):
        await TesseractOcr().recognize(b"png")
    assert "OCR_PROVIDER=none" in MISSING


async def test_an_unreadable_image_is_an_ocr_error() -> None:
    engine = TesseractOcr()
    engine._version = "5"  # skip the binary probe
    with pytest.raises(OcrError):
        await engine.recognize(b"not an image")
    assert engine.name == "tesseract 5"


def _image(text: str) -> bytes:
    img = Image.new("L", (900, 200), 255)
    ImageDraw.Draw(img).text((40, 60), text, fill=0, font=ImageFont.load_default(size=48))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract binary not installed")
async def test_real_tesseract_reads_words_with_boxes() -> None:
    page = await TesseractOcr(timeout_s=30).recognize(_image("COMMERCIAL INVOICE 2026"))
    texts = [w.text for w in page.words]
    assert "INVOICE" in texts
    word = page.words[texts.index("INVOICE")]
    assert 0 <= word.x0 < word.x1 <= 1
    assert 0 <= word.y0 < word.y1 <= 1
    assert page.engine.startswith("tesseract")


async def test_fake_ocr_scripts_pages_and_failures() -> None:
    words = [OcrWord("HELLO", 0, 0, 0.1, 0.1, 0, 0.9)]
    ocr = FakeOcr().script(b"a", words)
    assert [w.text for w in (await ocr.recognize(b"a")).words] == ["HELLO"]
    assert (await ocr.recognize(b"b")).words == ()
    assert len(ocr.calls) == 2
    assert ocr.name == "fake-ocr"
    with pytest.raises(OcrUnavailableError):
        await FakeOcr(available=False).recognize(b"a")
    from app.clients.ocr.fake import image_key

    with pytest.raises(OcrError):
        await FakeOcr(fail_keys={image_key(b"a")}).recognize(b"a")


@pytest.mark.parametrize(
    ("provider", "kind"), [("tesseract", TesseractOcr), ("fake", FakeOcr), ("none", type(None))]
)
def test_factory(monkeypatch: pytest.MonkeyPatch, provider: str, kind: type) -> None:
    monkeypatch.setattr(get_settings(), "ocr_provider", provider)
    factory.get_ocr.cache_clear()
    try:
        assert isinstance(factory.get_ocr(), kind)
    finally:
        factory.get_ocr.cache_clear()


def test_factory_rejects_unknown_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "ocr_provider", "magic")
    factory.get_ocr.cache_clear()
    try:
        with pytest.raises(ConfigError):
            factory.get_ocr()
    finally:
        factory.get_ocr.cache_clear()
