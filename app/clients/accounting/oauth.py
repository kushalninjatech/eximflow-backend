"""Signing in to Zoho Books, Xero and QuickBooks Online (ADR 0395 §1: each vendor's own OAuth 2.0
authorization-code flow, not Composio).

The port the accounting page's connect and callback use: the vendor's consent URL for a `state`
EximFlow made, the code exchanged for the token blob that `accounting_connections.credentials_ref`
stores (encrypted, ADR 0067), and revoking that blob on disconnect. The token blob and the code are
secrets: never logged, never returned by an API, kept out of every `repr`.

`fake` (development and test only) is the in-memory flow below; `live` needs the vendor adapters,
which are their own tickets (the same open item as `build_accounting_provider`), so until one
exists the factory says so instead of guessing an API (hard rule 11).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol
from urllib.parse import urlencode

from app.clients.accounting.base import AccountingAuthError, AccountingError
from app.core.accounting_constants import AccountingProviderKey, AccountingProviderMode
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


@dataclass(frozen=True)
class OAuthGrant:
    """What a successful code exchange gives: the token blob to store and the books it opens."""

    credentials: str = field(repr=False)
    external_org_id: str | None = None
    external_org_name: str | None = None


class AccountingOAuth(Protocol):
    def authorize_url(
        self, provider: AccountingProviderKey, *, state: str, redirect_uri: str
    ) -> str:
        """The vendor's consent page; it sends the browser back to `redirect_uri` with `code`
        and `state`."""
        ...

    async def exchange_code(
        self, provider: AccountingProviderKey, *, code: str, redirect_uri: str
    ) -> OAuthGrant:
        """Raises `AccountingAuthError` for a code the vendor refuses, `AccountingUnavailableError`
        when it can't be reached."""
        ...

    async def revoke(self, provider: AccountingProviderKey, credentials: str) -> None:
        """Revoke the token blob at the vendor (best effort: the caller forgets it anyway)."""
        ...


@dataclass
class FakeAccountingOAuth:
    """In-memory consent: any code but `REFUSED_CODE` is accepted; the grant is derived from the
    code, so the same code always gives the same synthetic tokens. Records what was revoked."""

    REFUSED_CODE = "refused"
    exchanged: list[tuple[AccountingProviderKey, str]] = field(default_factory=list)
    revoked: list[tuple[AccountingProviderKey, str]] = field(default_factory=list, repr=False)
    _failures: list[AccountingError] = field(default_factory=list)

    def fail_next(self, error: AccountingError) -> None:
        self._failures.append(error)

    def authorize_url(
        self, provider: AccountingProviderKey, *, state: str, redirect_uri: str
    ) -> str:
        query = urlencode(
            {
                "response_type": "code",
                "client_id": f"synthetic-{provider.value}-client",
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"https://{provider.value}.oauth.example/authorize?{query}"

    async def exchange_code(
        self, provider: AccountingProviderKey, *, code: str, redirect_uri: str
    ) -> OAuthGrant:
        if self._failures:
            raise self._failures.pop(0)
        if code == self.REFUSED_CODE:
            raise AccountingAuthError("The sign-in code was refused.")
        self.exchanged.append((provider, redirect_uri))
        digest = hashlib.sha256(f"{provider.value}:{code}".encode()).hexdigest()[:16]
        return OAuthGrant(
            credentials=(
                f'{{"access_token": "synthetic-access-{digest}", '
                f'"refresh_token": "synthetic-refresh-{digest}"}}'
            ),
            external_org_id=f"org-{digest[:8]}",
            external_org_name="Synthetic Books Ltd",
        )

    async def revoke(self, provider: AccountingProviderKey, credentials: str) -> None:
        if self._failures:
            raise self._failures.pop(0)
        self.revoked.append((provider, credentials))


@lru_cache
def _fake() -> FakeAccountingOAuth:
    return FakeAccountingOAuth()


def build_accounting_oauth(settings: Settings) -> AccountingOAuth:
    mode = AccountingProviderMode(settings.accounting_provider_mode)
    if mode is AccountingProviderMode.FAKE:
        if not settings.allows_fakes:
            raise ConfigError(
                "ACCOUNTING_PROVIDER_MODE=fake is for development and test only "
                f"(APP_ENV={settings.app_env})."
            )
        return _fake()
    # The vendor sign-in adapters come with the provider adapters (E10 adapter tickets).
    raise ConfigError("No accounting sign-in adapter in this build yet.")


def get_accounting_oauth() -> AccountingOAuth:
    return build_accounting_oauth(get_settings())
