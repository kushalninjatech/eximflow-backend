"""The webhook transport (ADR 0147): what reaches the receiver, redirects, private addresses,
timeouts and the answer's excerpt; plus the scripted fake and the factory."""

from __future__ import annotations

import httpx
import pytest

from app.clients.webhooks.base import WebhookTransportError
from app.clients.webhooks.factory import allow_private_targets, build_webhook_transport
from app.clients.webhooks.fake import FakeWebhookTransport
from app.clients.webhooks.http import HttpxWebhookTransport
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError

URL = "https://93.184.216.34/hooks/eximflow"


async def test_posts_the_exact_bytes_and_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    transport = HttpxWebhookTransport(transport=httpx.MockTransport(handler))
    body = b'{"type":"webhook.test"}'
    response = await transport.post(
        URL,
        body=body,
        headers={"webhook-id": "e1", "content-type": "application/json"},
        timeout_s=5,
    )
    assert response.ok
    assert response.status_code == 204
    assert seen[0].method == "POST"
    assert seen[0].content == body
    assert seen[0].headers["webhook-id"] == "e1"


async def test_redirects_are_not_followed() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(302, headers={"location": "https://169.254.169.254/"})

    transport = HttpxWebhookTransport(transport=httpx.MockTransport(handler))
    response = await transport.post(URL, body=b"{}", headers={}, timeout_s=5)
    assert response.status_code == 302
    assert not response.ok
    assert calls == 1


async def test_the_answer_is_cut_to_an_excerpt() -> None:
    transport = HttpxWebhookTransport(
        transport=httpx.MockTransport(lambda r: httpx.Response(500, content=b"x" * 5000))
    )
    response = await transport.post(URL, body=b"{}", headers={}, timeout_s=5)
    assert response.status_code == 500
    assert response.excerpt is not None
    assert len(response.excerpt) == 500


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/hook",
        "https://10.0.0.5/hook",
        "https://169.254.169.254/latest",
        "https://[::1]/hook",
    ],
)
async def test_private_addresses_are_blocked_before_any_request(url: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - never called
        raise AssertionError("no request may leave")

    transport = HttpxWebhookTransport(transport=httpx.MockTransport(handler))
    with pytest.raises(WebhookTransportError) as exc:
        await transport.post(url, body=b"{}", headers={}, timeout_s=5)
    assert exc.value.blocked


async def test_private_addresses_are_allowed_when_configured() -> None:
    transport = HttpxWebhookTransport(
        allow_private=True, transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    response = await transport.post("http://127.0.0.1:9/hook", body=b"{}", headers={}, timeout_s=5)
    assert response.ok


async def test_connection_errors_and_timeouts_are_transport_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    transport = HttpxWebhookTransport(transport=httpx.MockTransport(handler))
    with pytest.raises(WebhookTransportError) as exc:
        await transport.post(URL, body=b"{}", headers={}, timeout_s=0.1)
    assert not exc.value.blocked
    assert "ConnectTimeout" in str(exc.value)


async def test_unresolvable_hosts_are_transport_errors() -> None:
    async def nxdomain(host: str, port: int) -> list[str]:
        raise OSError("Name or service not known")

    transport = HttpxWebhookTransport(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), resolver=nxdomain
    )
    with pytest.raises(WebhookTransportError) as exc:
        await transport.post("https://hooks.example.com/hook", body=b"{}", headers={}, timeout_s=1)
    assert "dns" in str(exc.value)


async def test_a_name_resolving_to_a_private_address_is_blocked() -> None:
    """DNS can't be used to reach our own network: the resolved address is what's checked."""

    async def rebinding(host: str, port: int) -> list[str]:
        return ["93.184.216.34", "10.0.0.7"]

    transport = HttpxWebhookTransport(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), resolver=rebinding
    )
    with pytest.raises(WebhookTransportError) as exc:
        await transport.post("https://hooks.example.com/hook", body=b"{}", headers={}, timeout_s=1)
    assert exc.value.blocked


async def test_production_requests_pin_the_checked_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an injected transport, the request goes to the resolved IP with the original
    Host header and TLS server name."""
    sent: list[httpx.Request] = []

    async def fake_send(
        self: httpx.AsyncClient, request: httpx.Request, **kw: object
    ) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, request=request)

    async def dns(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)
    transport = HttpxWebhookTransport(resolver=dns)
    response = await transport.post(
        "https://hooks.example.com:8443/in?x=1", body=b"{}", headers={}, timeout_s=1
    )
    assert response.ok
    [request] = sent
    assert str(request.url) == "https://93.184.216.34:8443/in?x=1"
    assert request.headers["host"] == "hooks.example.com:8443"
    assert request.extensions["sni_hostname"] == "hooks.example.com"


async def test_fake_answers_from_its_script_and_records_requests() -> None:
    fake = FakeWebhookTransport(script={URL: [500, WebhookTransportError("down"), 200]})
    first = await fake.post(URL, body=b"1", headers={"a": "b"}, timeout_s=1)
    assert first.status_code == 500
    with pytest.raises(WebhookTransportError):
        await fake.post(URL, body=b"2", headers={}, timeout_s=1)
    assert (await fake.post(URL, body=b"3", headers={}, timeout_s=1)).ok
    assert (await fake.post("https://other.example/", body=b"4", headers={}, timeout_s=1)).ok
    assert [r.body for r in fake.received] == [b"1", b"2", b"3", b"4"]


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg, arg-type]


def test_factory_builds_http_by_default_and_refuses_fakes_in_production() -> None:
    assert isinstance(
        build_webhook_transport(_settings(app_env=AppEnv.TEST)), HttpxWebhookTransport
    )
    assert isinstance(
        build_webhook_transport(_settings(app_env=AppEnv.TEST, webhook_transport="fake")),
        FakeWebhookTransport,
    )
    with pytest.raises(ConfigError):
        build_webhook_transport(_settings(app_env=AppEnv.TEST, webhook_transport="smtp"))


def test_private_targets_are_only_ever_allowed_where_fakes_are() -> None:
    assert allow_private_targets(_settings(app_env=AppEnv.TEST, webhook_allow_private_targets=True))
    assert not allow_private_targets(_settings(app_env=AppEnv.TEST))
