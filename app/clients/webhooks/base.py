"""The port the webhook sender posts through (ADR 0004, ADR 0147). Vendor-free."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class WebhookResponse:
    status_code: int
    duration_ms: int
    # The start of the receiver's answer (text), for the delivery log.
    excerpt: str | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300


class WebhookTransportError(Exception):
    """No HTTP answer: DNS, connection, TLS or timeout. `blocked`: the address resolved to a
    private network (never retried: it won't fix itself)."""

    def __init__(
        self, message: str, *, blocked: bool = False, duration_ms: int | None = None
    ) -> None:
        super().__init__(message)
        self.blocked = blocked
        self.duration_ms = duration_ms


class WebhookTransport(Protocol):
    async def post(
        self, url: str, *, body: bytes, headers: Mapping[str, str], timeout_s: float
    ) -> WebhookResponse: ...
