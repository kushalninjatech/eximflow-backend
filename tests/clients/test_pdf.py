"""PDF renderer port (ADR 0052): the HTML-only fake, the factory and the WeasyPrint adapter."""

from __future__ import annotations

import pytest

from app.clients.pdf import factory
from app.clients.pdf.base import PdfRenderError
from app.clients.pdf.fake import BROKEN_MARKER, HtmlOnlyRenderer
from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError


async def test_html_only_renderer_returns_html() -> None:
    renderer = HtmlOnlyRenderer()
    out = await renderer.render("<p>x</p>")
    assert (out.mime_type, out.extension, out.is_pdf) == ("text/html", ".html", False)
    assert out.data == b"<p>x</p>"
    assert renderer.calls == 1
    with pytest.raises(PdfRenderError):
        await renderer.render(BROKEN_MARKER)


def _settings(monkeypatch: pytest.MonkeyPatch, **kw: object) -> None:
    s = Settings(_env_file=None, **kw)  # type: ignore[call-arg]
    monkeypatch.setattr(factory, "get_settings", lambda: s)
    factory.get_pdf_renderer.cache_clear()


def test_factory_picks_the_configured_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, app_env=AppEnv.TEST, pdf_renderer="html")
    assert isinstance(factory.get_pdf_renderer(), HtmlOnlyRenderer)
    _settings(monkeypatch, app_env=AppEnv.TEST, pdf_renderer="weasyprint")
    assert isinstance(factory.get_pdf_renderer(), WeasyPrintRenderer)
    factory.get_pdf_renderer.cache_clear()


def test_factory_refuses_the_fake_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, app_env=AppEnv.PRODUCTION, pdf_renderer="html")
    with pytest.raises(ConfigError):
        factory.get_pdf_renderer()
    _settings(monkeypatch, app_env=AppEnv.TEST, pdf_renderer="nope")
    with pytest.raises(ConfigError):
        factory.get_pdf_renderer()
    factory.get_pdf_renderer.cache_clear()


needs_pango = pytest.mark.skipif(
    not weasyprint_available(),
    reason="WeasyPrint needs Pango system libraries (macOS: DYLD_FALLBACK_LIBRARY_PATH)",
)


@needs_pango
async def test_weasyprint_renders_a_pdf() -> None:
    out = await WeasyPrintRenderer().render("<html><body><p>Synthetic &amp; Co</p></body></html>")
    assert out.is_pdf
    assert out.data.startswith(b"%PDF-")


@needs_pango
async def test_weasyprint_refuses_external_resources() -> None:
    with pytest.raises(PdfRenderError):
        await WeasyPrintRenderer().render('<img src="file:///etc/passwd"><p>x</p>')
    with pytest.raises(PdfRenderError):
        await WeasyPrintRenderer().render(
            '<link rel="stylesheet" href="http://example.test/a.css">'
        )


async def test_weasyprint_without_pango_is_a_render_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "weasyprint":
            raise OSError("cannot load library 'libgobject-2.0-0'")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert weasyprint_available() is False
    with pytest.raises(PdfRenderError, match="not available"):
        await WeasyPrintRenderer().render("<p>x</p>")


@needs_pango
@pytest.mark.parametrize("mime", ["font/ttf", "font/woff2", "image/png", "image/jpeg"])
def test_the_fetcher_allows_inline_fonts_and_images(mime: str) -> None:
    from app.clients.pdf.weasyprint import _blocking_fetcher

    result = _blocking_fetcher().fetch(f"data:{mime};base64,AAAA")
    assert result is not None


@needs_pango
@pytest.mark.parametrize(
    "url",
    [
        "data:font/otf;base64,AAAA",
        "data:application/font-woff;base64,AAAA",
        "data:image/svg+xml;base64,AAAA",
        "data:text/css;base64,AAAA",
        "data:font/ttf,AAAA",  # not base64
        "file:///etc/passwd",
        "http://example.test/font.ttf",
        "https://example.test/font.woff2",
    ],
)
def test_the_fetcher_still_refuses_everything_else(url: str) -> None:
    from weasyprint.urls import FatalURLFetchingError

    from app.clients.pdf.weasyprint import _blocking_fetcher

    with pytest.raises(FatalURLFetchingError):
        _blocking_fetcher().fetch(url)
