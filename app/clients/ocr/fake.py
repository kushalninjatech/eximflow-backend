"""Scripted OCR for tests and evals: words per image (by SHA-256 of the bytes) or a default."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.clients.ocr.base import OcrEngine, OcrError, OcrPage, OcrUnavailableError, OcrWord


def image_key(image: bytes) -> str:
    return hashlib.sha256(image).hexdigest()


@dataclass
class FakeOcr(OcrEngine):
    pages: dict[str, tuple[OcrWord, ...]] = field(default_factory=dict)
    default: tuple[OcrWord, ...] = ()
    available: bool = True
    fail_keys: set[str] = field(default_factory=set)
    calls: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return "fake-ocr"

    def script(self, image: bytes, words: Sequence[OcrWord]) -> FakeOcr:
        self.pages[image_key(image)] = tuple(words)
        return self

    async def recognize(self, image: bytes, *, languages: str = "eng") -> OcrPage:
        key = image_key(image)
        self.calls.append(key)
        if not self.available:
            raise OcrUnavailableError("OCR is not available (fake).")
        if key in self.fail_keys:
            raise OcrError("OCR could not read this page.")
        return OcrPage(self.pages.get(key, self.default), self.name)
