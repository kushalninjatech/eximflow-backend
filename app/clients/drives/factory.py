"""Drive factory: one client per supported provider, picked from `COMPOSIO_PROVIDER`.

With a Composio key the drive steps run through their own SDK client, pinned to the drive
toolkits' versions under the workspace's `COMPOSIO_TOOLKIT_VERSIONS` overrides (ADR 0108: a tool
never runs at "latest"). Without a key (dev/test only) every provider is an in-memory drive.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.drives.base import SUPPORTED_PROVIDERS, DriveClient, DriveClients, DriveProvider
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def drive_toolkit_versions(settings: Settings) -> dict[str, str]:
    """The pins for the drive client: our drive toolkit defaults, then the settings' pins (which
    already hold any `COMPOSIO_TOOLKIT_VERSIONS` override)."""
    from app.clients.drives.composio import TOOLKIT, TOOLKIT_VERSION

    return {TOOLKIT: TOOLKIT_VERSION, **settings.composio_toolkit_versions}


def build_drive_clients(settings: Settings) -> DriveClients:
    match settings.composio_provider:
        case "composio" if settings.composio_api_key is not None:
            from app.clients.composio.composio import ComposioSDKClient
            from app.clients.drives.composio import ComposioGoogleDrive

            composio = ComposioSDKClient(
                settings.composio_api_key.get_secret_value(),
                toolkit_versions=drive_toolkit_versions(settings),
            )
            clients: dict[DriveProvider, DriveClient] = {
                DriveProvider.GOOGLE_DRIVE: ComposioGoogleDrive(composio)
            }
            return {p: c for p, c in clients.items() if p in SUPPORTED_PROVIDERS}
        case "composio" | "fake" if settings.allows_fakes:
            from app.clients.drives.fake import FakeDrive

            return {p: FakeDrive(provider_value=p) for p in SUPPORTED_PROVIDERS}
    raise ConfigError(
        f"Unsupported Composio provider {settings.composio_provider!r} for drives in "
        f"{settings.app_env.value} (set COMPOSIO_API_KEY)"
    )


@lru_cache
def get_drive_clients() -> DriveClients:
    return build_drive_clients(get_settings())
