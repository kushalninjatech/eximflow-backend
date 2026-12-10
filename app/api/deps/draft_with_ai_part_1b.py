"""#604 Draft with AI part 1b

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from app.clients.ocr.base import OcrEngine
from app.clients.ocr.factory import get_ocr


def get_ai_draft_ocr() -> OcrEngine | None:
    """The OCR port for scanned draft sources (None when switched off); overridden in tests."""
    return get_ocr()
