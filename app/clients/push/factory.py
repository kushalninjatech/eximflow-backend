"""Web push client factory: on only with both VAPID keys and a subject (ADR 0432)."""

from __future__ import annotations

from functools import lru_cache

from app.clients.push.base import WebPushClient
from app.core.config import Settings, get_settings


def build_push_client(settings: Settings) -> WebPushClient | None:
    """None when VAPID keys are not configured: the channel is off, nothing is enqueued."""
    if not settings.web_push_enabled:
        return None
    from app.clients.push.webpush import PyWebPushClient

    assert settings.web_push_vapid_private_key is not None
    assert settings.web_push_subject is not None
    return PyWebPushClient(
        private_key=settings.web_push_vapid_private_key,
        subject=settings.web_push_subject,
        timeout_s=settings.web_push_timeout_s,
    )


@lru_cache
def get_push_client() -> WebPushClient | None:
    return build_push_client(get_settings())
