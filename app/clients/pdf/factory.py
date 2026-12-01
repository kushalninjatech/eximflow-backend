"""PDF renderer factory — `PDF_RENDERER=weasyprint|html` (html: development/test only)."""

from __future__ import annotations

from functools import lru_cache

from app.clients.pdf.base import PdfRenderer
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_pdf_renderer() -> PdfRenderer:
    settings = get_settings()
    match settings.pdf_renderer:
        case "weasyprint":
            from app.clients.pdf.weasyprint import WeasyPrintRenderer

            return WeasyPrintRenderer()
        case "html" if settings.allows_fakes:
            from app.clients.pdf.fake import HtmlOnlyRenderer

            return HtmlOnlyRenderer()
    raise ConfigError(f"Unsupported PDF renderer: {settings.pdf_renderer!r}")
