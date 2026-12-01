"""The tracking webhook route is thin: it hands the raw body and headers to the sync service and
renders its answer (no bearer auth; the signature is the authentication)."""

from __future__ import annotations

from collections.abc import Mapping

import httpx
from fastapi import FastAPI

from app.api.deps import get_tracking_sync_service
from app.core.exceptions import UnauthorizedError
from app.services.tracking_sync_service import WebhookAck


class StubSync:
    def __init__(self, ack: str | None) -> None:
        self.ack = ack
        self.calls: list[tuple[str, bytes, dict[str, str]]] = []

    async def webhook(self, provider: str, body: bytes, headers: Mapping[str, str]) -> WebhookAck:
        self.calls.append((provider, body, dict(headers)))
        if self.ack is None:
            raise UnauthorizedError("Invalid webhook signature.")
        return WebhookAck(self.ack)


async def test_raw_body_and_headers_reach_the_service(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    stub = StubSync("processed")
    app.dependency_overrides[get_tracking_sync_service] = lambda: stub
    r = await client.post(
        "/api/v1/webhooks/tracking/terminal49",
        content=b'{"data": {}}',
        headers={"X-T49-Webhook-Signature": "abc"},
    )
    assert r.status_code == 200
    assert r.json() == {"status": "processed"}
    provider, body, headers = stub.calls[0]
    assert (provider, body) == ("terminal49", b'{"data": {}}')
    assert headers["x-t49-webhook-signature"] == "abc"


async def test_rejections_are_problem_json(app: FastAPI, client: httpx.AsyncClient) -> None:
    app.dependency_overrides[get_tracking_sync_service] = lambda: StubSync(None)
    r = await client.post("/api/v1/webhooks/tracking/fake", content=b"{}")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
