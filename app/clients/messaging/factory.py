"""Messaging sender factory — `MESSAGING_PROVIDER=fake` (development/test only).

TODO(verify): real channel adapters (Composio Gmail/Outlook/WhatsApp) arrive with the integrations
module; each must honour the idempotency-key contract in `base.py` (verify how Composio exposes
provider idempotency, else keep a durable sent-key record in Redis/Postgres).
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.messaging.base import MessagingSender
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_messaging_sender(settings: Settings) -> MessagingSender:
    match settings.messaging_provider:
        case "fake" if settings.allows_fakes:
            from app.clients.messaging.fake import FakeMessagingSender

            return FakeMessagingSender()
    raise ConfigError(f"Unsupported messaging provider: {settings.messaging_provider!r}")


@lru_cache
def get_messaging_sender() -> MessagingSender:
    return build_messaging_sender(get_settings())
