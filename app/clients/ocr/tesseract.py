"""Tesseract OCR through pytesseract 0.3.13 (ADR 0048).

Tesseract (Apache-2.0) is a system binary; pytesseract (Apache-2.0) runs it as a subprocess and
parses its TSV output (`image_to_data(..., output_type=Output.DICT)`: `text`, `conf`, `left`,
`top`, `width`, `height`, `block_num`, `par_num`, `line_num`). Verified against the pytesseract
0.3.13 README and Tesseract 5.5.2 on 2026-12-01.

The binary is optional: without it `recognize` raises `OcrUnavailableError` with a message naming
the missing binary, and extraction falls back to vision reading. Only this module imports
pytesseract and Pillow for OCR.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Mapping, Sequence
from typing import Any

import pytesseract
from PIL import Image, UnidentifiedImageError

from app.clients.ocr.base import OcrEngine, OcrError, OcrPage, OcrUnavailableError, OcrWord

MISSING = (
    "OCR is not available: the tesseract binary was not found. Install it (apt-get install "
    "tesseract-ocr / brew install tesseract) or set TESSERACT_CMD, or set OCR_PROVIDER=none."
)


def words_from_tsv(data: Mapping[str, Sequence[Any]], width: int, height: int) -> list[OcrWord]:
    """Tesseract's TSV columns to normalised words. Empty tokens and non-word rows (conf -1) are
    dropped; lines are numbered by (block, paragraph, line) in reading order."""
    words: list[OcrWord] = []
    lines: dict[tuple[int, int, int], int] = {}
    for i, raw_text in enumerate(data.get("text", [])):
        text = str(raw_text).strip()
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if not text or conf < 0:
            continue
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        line = lines.setdefault(key, len(lines))
        left, top = int(data["left"][i]), int(data["top"][i])
        right, bottom = left + int(data["width"][i]), top + int(data["height"][i])
        words.append(
            OcrWord(
                text=text,
                x0=min(max(left / width, 0.0), 1.0),
                y0=min(max(top / height, 0.0), 1.0),
                x1=min(max(right / width, 0.0), 1.0),
                y1=min(max(bottom / height, 0.0), 1.0),
                line=line,
                confidence=min(max(conf / 100.0, 0.0), 1.0),
            )
        )
    return words


class TesseractOcr(OcrEngine):
    def __init__(self, *, cmd: str | None = None, timeout_s: float = 60.0) -> None:
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
        self._timeout_s = timeout_s
        self._version: str | None = None

    @property
    def name(self) -> str:
        return f"tesseract {self._version}" if self._version else "tesseract"

    def _ensure(self) -> None:
        if self._version is not None:
            return
        try:
            self._version = str(pytesseract.get_tesseract_version())
        except (pytesseract.TesseractNotFoundError, OSError) as exc:
            raise OcrUnavailableError(MISSING) from exc

    def _recognize(self, image: bytes, languages: str) -> OcrPage:
        self._ensure()
        try:
            with Image.open(io.BytesIO(image)) as opened:
                img = opened.convert("L")
        except (UnidentifiedImageError, OSError) as exc:
            raise OcrError("The page image could not be read.") from exc
        try:
            data = pytesseract.image_to_data(
                img,
                lang=languages,
                output_type=pytesseract.Output.DICT,
                timeout=self._timeout_s,
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise OcrUnavailableError(MISSING) from exc
        except (RuntimeError, pytesseract.TesseractError) as exc:
            raise OcrError("OCR could not read this page.") from exc
        return OcrPage(tuple(words_from_tsv(data, img.width, img.height)), self.name)

    async def recognize(self, image: bytes, *, languages: str = "eng") -> OcrPage:
        return await asyncio.to_thread(self._recognize, image, languages)
