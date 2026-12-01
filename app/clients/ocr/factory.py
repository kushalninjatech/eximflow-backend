"""OCR factory — `OCR_PROVIDER`: tesseract | fake (development/test) | none. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.ocr.base import OcrEngine
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_ocr() -> OcrEngine | None:
    """None when OCR is switched off: scans are then read by a vision model."""
    settings = get_settings()
    match settings.ocr_provider:
        case "tesseract":
            from app.clients.ocr.tesseract import TesseractOcr

            return TesseractOcr(cmd=settings.tesseract_cmd, timeout_s=settings.ocr_timeout_s)
        case "fake" if settings.allows_fakes:
            from app.clients.ocr.fake import FakeOcr

            return FakeOcr()
        case "none":
            return None
    raise ConfigError(f"Unsupported OCR provider: {settings.ocr_provider!r}")
