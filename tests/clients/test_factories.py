from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.clients.auth.factory import get_auth_provider
from app.clients.storage.base import tenant_key
from app.clients.storage.factory import get_storage
from app.core.config import get_settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError
from app.core.tenancy import TenantContext


@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    get_settings.cache_clear()
    get_auth_provider.cache_clear()
    get_storage.cache_clear()
    monkeypatch.setenv("APP_ENV", AppEnv.PRODUCTION.value)
    yield
    get_settings.cache_clear()
    get_auth_provider.cache_clear()
    get_storage.cache_clear()


def test_fake_adapters_refused_in_production(production: None) -> None:
    with pytest.raises(ConfigError, match="auth provider"):
        get_auth_provider()
    with pytest.raises(ConfigError, match="storage provider"):
        get_storage()


def test_storage_keys_are_tenant_scoped(tenant_a: TenantContext) -> None:
    assert tenant_key(tenant_a, "docs/bl.pdf") == f"tenants/{tenant_a.tenant_id}/docs/bl.pdf"
    for bad in ["", "/etc/passwd", "docs/../../other", ".."]:
        with pytest.raises(ValueError, match="invalid object key"):
            tenant_key(tenant_a, bad)


async def test_fake_storage_cannot_read_across_tenants(
    tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    from app.clients.storage.fake import FakeStorage
    from app.core.exceptions import NotFoundError

    storage = FakeStorage()
    await storage.put(tenant_a, "docs/bl.pdf", b"%PDF", "application/pdf")
    assert await storage.get(tenant_a, "docs/bl.pdf") == b"%PDF"
    with pytest.raises(NotFoundError):
        await storage.get(tenant_b, "docs/bl.pdf")
