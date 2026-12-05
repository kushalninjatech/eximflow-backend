"""Web push port: one encrypted browser notification to one subscription (ADR 0432).

Vendor-free. Only the outbox sender for `notification.push` calls this. The payload is minimal
(`title`, `body`, `url`): lock screens are public, so nothing about money or parties goes in it.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict


class PushTarget(BaseModel):
    """A browser's push subscription as the browser reported it."""

    model_config = ConfigDict(frozen=True)

    endpoint: str
    p256dh: str
    auth: str


class PushMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str
    body: str
    # An in-app path (never an absolute URL): the service worker opens it on tap.
    url: str


class PushError(Exception):
    """A push that did not go. `gone` means the push service says the subscription no longer
    exists (404/410): never retry, turn the subscription off. `retryable` failures are worth
    another attempt later (429, 5xx, timeouts)."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        gone: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.gone = gone
        self.status_code = status_code


class WebPushClient(Protocol):
    async def send(self, target: PushTarget, message: PushMessage, *, ttl_s: int) -> None:
        """Send once; raises `PushError` when the push service did not accept it."""
        ...
