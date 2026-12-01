"""Composio factory — picks the implementation from `COMPOSIO_PROVIDER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.composio.base import ComposioClient
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_composio() -> ComposioClient:
    settings = get_settings()
    match settings.composio_provider:
        case "composio" if settings.composio_api_key is not None:
            from app.clients.composio.composio import ComposioSDKClient

            return ComposioSDKClient(
                settings.composio_api_key.get_secret_value(),
                toolkit_versions=settings.composio_toolkit_versions,
            )
        case "composio" if settings.allows_fakes:
            # Local runs and tests without a key: behave like an empty Composio project.
            from app.clients.composio.fake import FakeComposioClient

            return FakeComposioClient()
        case "fake" if settings.allows_fakes:
            from app.clients.composio.fake import FakeComposioClient

            return FakeComposioClient()
    raise ConfigError(
        f"Unsupported Composio provider {settings.composio_provider!r} for "
        f"{settings.app_env.value} (set COMPOSIO_API_KEY)"
    )
