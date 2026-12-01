"""OCR port: a page image in, words with boxes out (ADR 0048).

Vendor-free: the engine lives only in its adapter (`tesseract.py`). Boxes are normalised to the
image (0..1, origin top-left) like the PDF text layer's (ADR 0029), so evidence matching
(`app.core.evidence`) treats both the same way. Each word also carries the engine's confidence
(0..1), which feeds the evidence-quality signal of a field's confidence score.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.core.evidence import WordBox


class OcrUnavailableError(Exception):
    """OCR can't run here (engine not installed or misconfigured). Callers fall back to vision
    reading; the message names what is missing so an operator can fix it."""


class OcrError(Exception):
    """This image could not be read (corrupt image, timeout)."""


@dataclass(frozen=True, slots=True)
class OcrWord:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    line: int
    confidence: float  # 0..1

    def as_word_box(self) -> WordBox:
        return WordBox(self.text, self.x0, self.y0, self.x1, self.y1, self.line)


@dataclass(frozen=True, slots=True)
class OcrPage:
    words: tuple[OcrWord, ...]
    engine: str  # e.g. "tesseract 5.5.2"

    @property
    def word_boxes(self) -> list[WordBox]:
        return [w.as_word_box() for w in self.words]

    @property
    def mean_confidence(self) -> float:
        if not self.words:
            return 0.0
        return sum(w.confidence for w in self.words) / len(self.words)


class OcrEngine(Protocol):
    @property
    def name(self) -> str: ...

    async def recognize(self, image: bytes, *, languages: str = "eng") -> OcrPage:
        """Words of one page image (PNG/JPEG), in reading order.

        Raises `OcrUnavailableError` when the engine can't run at all, `OcrError` for one bad
        image."""
        ...
