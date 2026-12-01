"""HTML-only renderer: returns the HTML itself (tests, and machines without Pango).

Generated documents stored through it are HTML files, never PDFs, so nobody mistakes them for
the real thing.
"""

from __future__ import annotations

from app.clients.pdf.base import PdfRenderError, RenderedFile

BROKEN_MARKER = "FAKE-PDF-FAILURE"


class HtmlOnlyRenderer:
    def __init__(self) -> None:
        self.calls = 0

    async def render(self, html: str) -> RenderedFile:
        self.calls += 1
        if BROKEN_MARKER in html:
            raise PdfRenderError("The document could not be converted to PDF.")
        return RenderedFile(data=html.encode("utf-8"), mime_type="text/html", extension=".html")
