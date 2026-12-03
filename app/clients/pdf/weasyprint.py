"""WeasyPrint 70.0 adapter (BSD-3-Clause; ADR 0052).

Verified against the WeasyPrint 70.0 docs (2026-12-01): `weasyprint.HTML(string=..., base_url=...,
url_fetcher=<urls.URLFetcher instance>)` and `HTML.write_pdf()` returning `bytes` when no target is
given; `urls.URLFetcher.fetch(url, headers=None)`; raising `urls.FatalURLFetchingError` from a
fetcher stops rendering (other fetch errors only skip the resource).

Runtime requirement: Pango >= 1.44 (with HarfBuzz and fontconfig) as system libraries. On macOS
with Homebrew, start the process with `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`. The module
imports WeasyPrint lazily so the rest of the app runs where Pango is missing.

Safety: every URL fetch is refused except inline `data:image/png` / `data:image/jpeg` URIs (the
logo, inlined by the compose service from a stored, sniffed image) and `data:font/ttf` /
`data:font/woff2` URIs (the vendored Arabic fonts, ticket #141), so a template can never read
local files or reach the network. Conversion is CPU-bound, so it runs in a worker thread.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.clients.pdf.base import PdfRenderError, RenderedFile

INLINE_ASSET_PREFIXES = (
    "data:image/png;base64,",
    "data:image/jpeg;base64,",
    "data:font/ttf;base64,",
    "data:font/woff2;base64,",
)


def _blocking_fetcher() -> Any:
    from weasyprint.urls import FatalURLFetchingError, URLFetcher

    class _NoFetch(URLFetcher):  # type: ignore[misc]
        def fetch(self, url: str, headers: Any = None) -> Any:
            if url.startswith(INLINE_ASSET_PREFIXES):
                return super().fetch(url, headers)
            raise FatalURLFetchingError(f"external resources are not allowed: {url[:80]}")

    return _NoFetch()


def _convert(html: str) -> bytes:
    try:
        import weasyprint
    except OSError as exc:  # Pango/GObject missing
        raise PdfRenderError("PDF rendering is not available on this server.") from exc
    from weasyprint.urls import FatalURLFetchingError

    try:
        pdf = weasyprint.HTML(string=html, url_fetcher=_blocking_fetcher()).write_pdf()
    # FatalURLFetchingError derives from BaseException in WeasyPrint 70, so name it explicitly.
    except (Exception, FatalURLFetchingError) as exc:
        raise PdfRenderError("The document could not be converted to PDF.") from exc
    if not isinstance(pdf, bytes) or not pdf.startswith(b"%PDF-"):
        raise PdfRenderError("The document could not be converted to PDF.")
    return pdf


class WeasyPrintRenderer:
    async def render(self, html: str) -> RenderedFile:
        data = await asyncio.to_thread(_convert, html)
        return RenderedFile(data=data, mime_type="application/pdf", extension=".pdf")


def weasyprint_available() -> bool:
    """True when the system libraries WeasyPrint needs can be loaded."""
    try:
        import weasyprint  # noqa: F401
    except OSError:
        return False
    return True
