"""HTML to PDF interface for generated documents (ADR 0052). Vendor-free.

The HTML is produced by our sandboxed template renderer from master data. Converters must never
fetch anything from the network or the file system: every asset (logo, fonts) is inlined.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class PdfRenderError(Exception):
    """The HTML could not be converted. The message is safe to show."""


@dataclass(frozen=True, slots=True)
class RenderedFile:
    data: bytes
    mime_type: str  # application/pdf, or text/html from the HTML-only fake
    extension: str  # ".pdf" / ".html"

    @property
    def is_pdf(self) -> bool:
        return self.mime_type == "application/pdf"


class PdfRenderer(Protocol):
    async def render(self, html: str) -> RenderedFile:
        """Convert a complete HTML document. Raises `PdfRenderError`."""
        ...
