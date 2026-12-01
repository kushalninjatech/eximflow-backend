"""Storage download names, the virus-scan hook and the document client factories."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import unquote

import pytest

from app.clients.rendering import factory as rendering_factory
from app.clients.rendering.fake import FakeRenderer
from app.clients.rendering.pdfium import PdfiumRenderer
from app.clients.scanning import factory as scanning_factory
from app.clients.scanning.fake import MARKER, FakeScanner
from app.clients.scanning.noop import NoopScanner
from app.clients.storage.base import content_disposition
from app.clients.storage.fake import FakeStorage
from app.core.config import get_settings
from app.core.exceptions import ConfigError
from app.core.tenancy import TenantContext


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("invoice.pdf", "attachment; filename=\"invoice.pdf\"; filename*=UTF-8''invoice.pdf"),
        (
            "Rechnung Müller.pdf",
            'attachment; filename="Rechnung M_ller.pdf"; '
            "filename*=UTF-8''Rechnung%20M%C3%BCller.pdf",
        ),
        ('a"b;c%.pdf', "attachment; filename=\"a_b_c_.pdf\"; filename*=UTF-8''a%22b%3Bc%25.pdf"),
        ("x\r\ny/z.pdf", "attachment; filename=\"xyz.pdf\"; filename*=UTF-8''xyz.pdf"),
        ("", "attachment; filename=\"file\"; filename*=UTF-8''file"),
    ],
)
def test_content_disposition(name: str, expected: str) -> None:
    assert content_disposition(name) == expected


async def test_fake_signed_url_carries_the_download_name(tenant_a: TenantContext) -> None:
    storage = FakeStorage()
    url = await storage.signed_url(tenant_a, "k", timedelta(seconds=60), download_name="bl.pdf")
    assert url.startswith(f"fake://tenants/{tenant_a.tenant_id}/k?expires=60&download=")
    assert 'filename="bl.pdf"' in unquote(url)
    plain = await storage.signed_url(tenant_a, "k", timedelta(seconds=60))
    assert "download" not in plain


async def test_noop_scanner_passes_everything() -> None:
    result = await NoopScanner().scan(MARKER, "x.pdf")
    assert result.clean


async def test_fake_scanner_rejects_the_marker() -> None:
    scanner = FakeScanner()
    assert (await scanner.scan(b"%PDF-1.4 clean", "a.pdf")).clean
    bad = await scanner.scan(b"%PDF-1.4 " + MARKER, "b.pdf")
    assert not bad.clean
    assert bad.signature
    assert scanner.scanned == ["a.pdf", "b.pdf"]


@pytest.fixture
def fresh_factories() -> None:
    rendering_factory.get_renderer.cache_clear()
    scanning_factory.get_virus_scanner.cache_clear()


@pytest.mark.usefixtures("fresh_factories")
def test_factories_pick_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    assert isinstance(rendering_factory.get_renderer(), PdfiumRenderer)
    assert isinstance(scanning_factory.get_virus_scanner(), NoopScanner)
    rendering_factory.get_renderer.cache_clear()
    scanning_factory.get_virus_scanner.cache_clear()
    monkeypatch.setattr(settings, "document_renderer", "fake")
    monkeypatch.setattr(settings, "virus_scanner", "fake")
    assert isinstance(rendering_factory.get_renderer(), FakeRenderer)
    assert isinstance(scanning_factory.get_virus_scanner(), FakeScanner)
    rendering_factory.get_renderer.cache_clear()
    scanning_factory.get_virus_scanner.cache_clear()


@pytest.mark.usefixtures("fresh_factories")
@pytest.mark.parametrize(
    ("attr", "factory"),
    [
        ("document_renderer", rendering_factory.get_renderer),
        ("virus_scanner", scanning_factory.get_virus_scanner),
    ],
)
def test_factories_refuse_unknown_and_fakes_in_production(
    monkeypatch: pytest.MonkeyPatch, attr: str, factory: object
) -> None:
    from app.core.constants import AppEnv

    settings = get_settings()
    monkeypatch.setattr(settings, attr, "nonsense")
    with pytest.raises(ConfigError):
        factory()  # type: ignore[operator]
    factory.cache_clear()  # type: ignore[attr-defined]
    monkeypatch.setattr(settings, attr, "fake")
    monkeypatch.setattr(settings, "app_env", AppEnv.PRODUCTION)
    with pytest.raises(ConfigError):
        factory()  # type: ignore[operator]
    factory.cache_clear()  # type: ignore[attr-defined]


def test_s3_uses_the_default_credential_chain_without_static_keys() -> None:
    from pydantic import SecretStr

    from app.clients.storage.s3 import static_credentials
    from app.core.config import Settings

    base = Settings(_env_file=None)  # type: ignore[call-arg]
    assert static_credentials(base) == {
        "aws_access_key_id": "rustfsadmin",
        "aws_secret_access_key": "rustfsadmin",
    }
    cell = base.model_copy(update={"s3_access_key": SecretStr(""), "s3_secret_key": None})
    assert static_credentials(cell) == {}
