"""Tracking providers available in this process (ADR 0004, 0055). One registry per process.

Terminal49 is enabled when `TERMINAL49_API_KEY` is set, a DCSA endpoint when `DCSA_TNT_BASE_URL`
is set, ShipsGo when `SHIPSGO_API_KEY` is set (#321), and the fake only in development and test. `TRACKING_PROVIDER` names the default for new
subscriptions; in development/test it falls back to the fake when the named one isn't configured.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from app.clients.tracking.base import TrackingProvider
from app.core.config import Settings, get_settings
from app.core.tracking_constants import TrackingProviderName


@dataclass(frozen=True)
class TrackingProviders:
    providers: dict[str, TrackingProvider]
    default_name: str | None

    def get(self, name: str) -> TrackingProvider | None:
        return self.providers.get(name)

    @property
    def default(self) -> TrackingProvider | None:
        return self.providers.get(self.default_name) if self.default_name else None


def build_tracking_providers(settings: Settings) -> TrackingProviders:
    providers: dict[str, TrackingProvider] = {}
    if settings.terminal49_api_key is not None:
        from app.clients.tracking.terminal49 import Terminal49Provider

        secret = settings.terminal49_webhook_secret
        providers[TrackingProviderName.TERMINAL49.value] = Terminal49Provider(
            settings.terminal49_api_key.get_secret_value(),
            webhook_secret=secret.get_secret_value() if secret else None,
            base_url=settings.terminal49_base_url,
        )
    if settings.dcsa_tnt_base_url:
        from app.clients.tracking.dcsa import DcsaTrackTraceProvider

        key, secret = settings.dcsa_tnt_api_key, settings.dcsa_tnt_webhook_secret
        providers[TrackingProviderName.DCSA.value] = DcsaTrackTraceProvider(
            settings.dcsa_tnt_base_url,
            api_key=key.get_secret_value() if key else None,
            webhook_secret=secret.get_secret_value() if secret else None,
        )
    # --- #321 shipsgo
    if settings.shipsgo_api_key is not None:
        from app.clients.tracking.shipsgo import ShipsGoProvider

        shipsgo_secret = settings.shipsgo_webhook_secret
        providers[TrackingProviderName.SHIPSGO.value] = ShipsGoProvider(
            settings.shipsgo_api_key.get_secret_value(),
            webhook_secret=shipsgo_secret.get_secret_value() if shipsgo_secret else None,
            base_url=settings.shipsgo_base_url,
        )
    # --- end #321 shipsgo
    if settings.allows_fakes:
        from app.clients.tracking.fake import FakeTrackingProvider

        providers[TrackingProviderName.FAKE.value] = FakeTrackingProvider()
    default: str | None = settings.tracking_provider
    if default not in providers:
        default = TrackingProviderName.FAKE.value if settings.allows_fakes else None
    return TrackingProviders(providers, default)


@lru_cache
def get_tracking_providers() -> TrackingProviders:
    return build_tracking_providers(get_settings())
