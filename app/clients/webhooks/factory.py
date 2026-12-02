"""Webhook transport factory — `WEBHOOK_TRANSPORT=http | fake` (fake: development/test only)."""

from __future__ import annotations

from functools import lru_cache

from app.clients.webhooks.base import WebhookTransport
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def allow_private_targets(settings: Settings) -> bool:
    """Private and plain-http targets only where fakes are allowed (development, tests)."""
    return settings.webhook_allow_private_targets and settings.allows_fakes


def build_webhook_transport(settings: Settings) -> WebhookTransport:
    match settings.webhook_transport:
        case "http":
            from app.clients.webhooks.http import HttpxWebhookTransport

            return HttpxWebhookTransport(allow_private=allow_private_targets(settings))
        case "fake" if settings.allows_fakes:
            from app.clients.webhooks.fake import FakeWebhookTransport

            return FakeWebhookTransport()
    raise ConfigError(f"Unsupported webhook transport: {settings.webhook_transport!r}")


@lru_cache
def get_webhook_transport() -> WebhookTransport:
    return build_webhook_transport(get_settings())
