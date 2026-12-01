"""A scripted webhook receiver for tests and local development."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from app.clients.webhooks.base import WebhookResponse, WebhookTransport, WebhookTransportError


@dataclass(frozen=True)
class Received:
    url: str
    body: bytes
    headers: dict[str, str]


@dataclass
class FakeWebhookTransport(WebhookTransport):
    """Answers 200 unless `script[url]` holds what to answer next: a status code, or an
    exception to raise. Records every request in `received`."""

    script: dict[str, list[int | Exception]] = field(default_factory=dict)
    default_status: int = 200
    received: list[Received] = field(default_factory=list)

    async def post(
        self, url: str, *, body: bytes, headers: Mapping[str, str], timeout_s: float
    ) -> WebhookResponse:
        self.received.append(Received(url, body, dict(headers)))
        queue = self.script.get(url)
        outcome: int | Exception = queue.pop(0) if queue else self.default_status
        if isinstance(outcome, WebhookTransportError):
            raise outcome
        if isinstance(outcome, Exception):
            raise WebhookTransportError(type(outcome).__name__) from outcome
        return WebhookResponse(outcome, 1, "ok" if 200 <= outcome < 300 else "error")
