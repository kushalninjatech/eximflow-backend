"""Auth provider factory — picks the implementation from `AUTH_PROVIDER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.auth.base import AuthProvider
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_auth_provider() -> AuthProvider:
    settings = get_settings()
    match settings.auth_provider:
        case "fake" if settings.allows_fakes:
            from app.clients.auth.fake import FakeAuthProvider

            return FakeAuthProvider()
        case "clerk" | "oidc":
            from app.clients.auth.oidc import OIDCAuthProvider

            return OIDCAuthProvider(settings)
    raise ConfigError(
        f"Unsupported auth provider {settings.auth_provider!r} for {settings.app_env.value}"
    )
