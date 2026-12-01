"""Auth provider factory — picks the implementation from `AUTH_PROVIDER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.auth.base import AuthProvider, OrganizationDirectory
from app.core.config import Settings, get_settings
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


@lru_cache
def get_organization_directory() -> OrganizationDirectory | None:
    """The auth provider's organization API, or None when none is configured (invitations then
    wait in the outbox). One per process."""
    return build_organization_directory(get_settings())


def build_organization_directory(settings: Settings) -> OrganizationDirectory | None:
    if settings.clerk_secret_key is not None:
        from app.clients.auth.clerk import ClerkOrganizationDirectory

        return ClerkOrganizationDirectory(
            settings.clerk_secret_key.get_secret_value(), base_url=settings.clerk_api_url
        )
    if settings.auth_provider == "fake" and settings.allows_fakes:
        from app.clients.auth.fake import FakeOrganizationDirectory

        return FakeOrganizationDirectory()
    return None
