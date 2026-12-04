"""Accounting providers (ADR 0004, ADR 0395) — `ACCOUNTING_PROVIDER_MODE=live|fake`.

`fake` (one in-memory provider per key, shared in the process so tests can read its books) is
allowed only in development and test; anywhere else the factory refuses it. `live` selects the
vendor adapter for the connection's provider; the adapters are built in their own tickets, so
until one exists the factory says so instead of guessing an API (hard rule 11).
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.accounting.base import AccountingProvider
from app.clients.accounting.fake import FakeAccountingProvider
from app.core.accounting_constants import AccountingProviderKey, AccountingProviderMode
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


@lru_cache
def _fake(provider: AccountingProviderKey) -> FakeAccountingProvider:
    return FakeAccountingProvider(name=provider)


def build_accounting_provider(
    settings: Settings, provider: AccountingProviderKey
) -> AccountingProvider:
    mode = AccountingProviderMode(settings.accounting_provider_mode)
    if mode is AccountingProviderMode.FAKE:
        if not settings.allows_fakes:
            raise ConfigError(
                "ACCOUNTING_PROVIDER_MODE=fake is for development and test only "
                f"(APP_ENV={settings.app_env})."
            )
        return _fake(provider)
    # TODO(verify): the Zoho Books, Xero and QuickBooks Online adapters (E10 adapter tickets).
    raise ConfigError(f"No accounting adapter for {provider.value!r} in this build yet.")


def get_accounting_provider(provider: AccountingProviderKey) -> AccountingProvider:
    return build_accounting_provider(get_settings(), provider)
