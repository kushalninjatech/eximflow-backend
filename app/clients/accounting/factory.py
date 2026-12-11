"""Accounting providers (ADR 0004, ADR 0395) — `ACCOUNTING_PROVIDER_MODE=live|fake`.

`fake` (one in-memory provider per key, shared in the process so tests can read its books) is
allowed only in development and test; anywhere else the factory refuses it. `live` selects the
vendor adapter for the connection's provider; the adapters are built in their own tickets, so
until one exists the factory says so instead of guessing an API (hard rule 11).
"""

from __future__ import annotations

from functools import lru_cache

import httpx

from app.clients.accounting.base import AccountingProvider
from app.clients.accounting.fake import FakeAccountingProvider
from app.clients.accounting.quickbooks import QuickBooksProvider
from app.clients.accounting.xero import XeroProvider
from app.clients.accounting.zoho_books import CredentialsCallback, ZohoBooksProvider
from app.core.accounting_constants import AccountingProviderKey, AccountingProviderMode
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


@lru_cache
def _fake(provider: AccountingProviderKey) -> FakeAccountingProvider:
    return FakeAccountingProvider(name=provider)


# --- #335 Zoho Books: one provider (and HTTP client) per build, so nothing is shared between
# connections or tenants; the caller passes the callback that stores a refreshed token blob.
def _zoho_provider(
    settings: Settings, on_credentials_refreshed: CredentialsCallback | None
) -> ZohoBooksProvider:
    if not settings.zoho_client_id or settings.zoho_client_secret is None:
        raise ConfigError("Zoho Books is unavailable: ZOHO_CLIENT_ID / ZOHO_CLIENT_SECRET not set.")
    return ZohoBooksProvider(
        httpx.AsyncClient(timeout=30.0),
        client_id=settings.zoho_client_id,
        client_secret=settings.zoho_client_secret.get_secret_value(),
        on_credentials_refreshed=on_credentials_refreshed,
    )


# --- end #335


# --- #337 QuickBooks Online
def _quickbooks_provider(
    settings: Settings, on_credentials_refreshed: CredentialsCallback | None
) -> QuickBooksProvider:
    if not settings.quickbooks_client_id or settings.quickbooks_client_secret is None:
        raise ConfigError(
            "QuickBooks is unavailable: QUICKBOOKS_CLIENT_ID / QUICKBOOKS_CLIENT_SECRET not set."
        )
    return QuickBooksProvider(
        httpx.AsyncClient(timeout=30.0),
        client_id=settings.quickbooks_client_id,
        client_secret=settings.quickbooks_client_secret.get_secret_value(),
        default_environment=settings.quickbooks_environment,
        on_credentials_refreshed=on_credentials_refreshed,
    )


# --- end #337


# --- #336 Xero: same shape as Zoho Books above.
def _xero_provider(
    settings: Settings, on_credentials_refreshed: CredentialsCallback | None
) -> XeroProvider:
    if not settings.xero_client_id or settings.xero_client_secret is None:
        raise ConfigError("Xero is unavailable: XERO_CLIENT_ID / XERO_CLIENT_SECRET not set.")
    return XeroProvider(
        httpx.AsyncClient(timeout=30.0),
        client_id=settings.xero_client_id,
        client_secret=settings.xero_client_secret.get_secret_value(),
        on_credentials_refreshed=on_credentials_refreshed,
    )


# --- end #336


def build_accounting_provider(
    settings: Settings,
    provider: AccountingProviderKey,
    *,
    on_credentials_refreshed: CredentialsCallback | None = None,
) -> AccountingProvider:
    mode = AccountingProviderMode(settings.accounting_provider_mode)
    if mode is AccountingProviderMode.FAKE:
        if not settings.allows_fakes:
            raise ConfigError(
                "ACCOUNTING_PROVIDER_MODE=fake is for development and test only "
                f"(APP_ENV={settings.app_env})."
            )
        return _fake(provider)
    if provider is AccountingProviderKey.ZOHO_BOOKS:
        return _zoho_provider(settings, on_credentials_refreshed)
    if provider is AccountingProviderKey.QUICKBOOKS:
        return _quickbooks_provider(settings, on_credentials_refreshed)
    if provider is AccountingProviderKey.XERO:  # --- #336
        return _xero_provider(settings, on_credentials_refreshed)
    # TODO(verify): the Zoho Books, Xero and QuickBooks Online adapters (E10 adapter tickets).
    raise ConfigError(f"No accounting adapter for {provider.value!r} in this build yet.")


def get_accounting_provider(
    provider: AccountingProviderKey,
    *,
    on_credentials_refreshed: CredentialsCallback | None = None,
) -> AccountingProvider:
    return build_accounting_provider(
        get_settings(), provider, on_credentials_refreshed=on_credentials_refreshed
    )
