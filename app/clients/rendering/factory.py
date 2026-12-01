"""Renderer factory — picks the implementation from `DOCUMENT_RENDERER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.rendering.base import DocumentRenderer
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_renderer() -> DocumentRenderer:
    settings = get_settings()
    match settings.document_renderer:
        case "pdfium":
            from app.clients.rendering.pdfium import PdfiumRenderer

            return PdfiumRenderer()
        case "fake" if settings.allows_fakes:
            from app.clients.rendering.fake import FakeRenderer

            return FakeRenderer()
    raise ConfigError(f"Unsupported document renderer: {settings.document_renderer!r}")
