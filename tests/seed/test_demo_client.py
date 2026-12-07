"""DemoClient.call_full / call against a mocked transport (no Docker)."""

from __future__ import annotations

import httpx
import pytest

from app.seed.demo import DemoClient, DemoResponse, DemoSeedError


def _client(handler: httpx.MockTransport) -> DemoClient:
    return DemoClient(httpx.AsyncClient(transport=handler, base_url="http://demo"), "org")


def _created(_: httpx.Request) -> httpx.Response:
    return httpx.Response(201, headers={"ETag": 'W/"3"'}, json={"id": "x", "version": 3})


async def test_call_full_returns_status_headers_body() -> None:
    api = _client(httpx.MockTransport(_created))
    r = await api.call_full("POST", "/things", {"a": 1})
    assert isinstance(r, DemoResponse)
    assert r.status == 201
    assert r.headers["ETag"] == 'W/"3"'
    assert r.headers["etag"] == 'W/"3"'
    assert r.body == {"id": "x", "version": 3}


async def test_empty_body_is_none() -> None:
    api = _client(httpx.MockTransport(lambda _: httpx.Response(204)))
    r = await api.call_full("DELETE", "/things/1", expect=(204,))
    assert r.body is None
    assert await api.call("DELETE", "/things/1", expect=(204,)) is None


async def test_unexpected_status_raises_demo_seed_error() -> None:
    api = _client(httpx.MockTransport(lambda _: httpx.Response(409, text="nope")))
    with pytest.raises(DemoSeedError) as full:
        await api.call_full("POST", "/things")
    with pytest.raises(DemoSeedError) as plain:
        await api.call("POST", "/things")
    assert str(full.value) == "POST /things: 409 nope"
    assert str(plain.value) == "POST /things: 409 nope"


async def test_call_returns_body_only() -> None:
    api = _client(httpx.MockTransport(_created))
    assert await api.call("POST", "/things", {"a": 1}) == {"id": "x", "version": 3}
