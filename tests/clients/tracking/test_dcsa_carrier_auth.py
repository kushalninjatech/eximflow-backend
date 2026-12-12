"""Per-carrier authentication of the DCSA adapter (#320): API-key header and OAuth2 client
credentials, picked by the carrier's SCAC. The DCSA T&T 2.2.0 OpenAPI defines no security scheme,
so each carrier's choice is configuration. Mock transport only."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.clients.tracking.base import SubscriptionRef, TrackingError, TrackingRejectedError
from app.clients.tracking.dcsa import DcsaTrackTraceProvider
from app.core import clock
from app.core.config import DcsaCarrierSettings, Settings
from app.core.tracking_constants import TrackingRefType

REF = TrackingRefType.CONTAINER


def ref(scac: str | None) -> SubscriptionRef:
    return SubscriptionRef(ref_type=REF, ref_value="C1", carrier_scac=scac)


def oauth(**over: Any) -> DcsaCarrierSettings:
    base: dict[str, Any] = {
        "base_url": "https://oauth.test/tnt/v2",
        "auth": "oauth2_client_credentials",
        "token_url": "https://auth.test/token",
        "client_id": "cid",
        "client_secret": SecretStr("csecret"),
    }
    return DcsaCarrierSettings(**{**base, **over})


def header_key() -> DcsaCarrierSettings:
    return DcsaCarrierSettings(
        base_url="https://key.test/tnt/v2", api_key=SecretStr("kk"), api_key_header="X-Carrier-Key"
    )


def provider(handler: Any, carriers: dict[str, DcsaCarrierSettings]) -> DcsaTrackTraceProvider:
    return DcsaTrackTraceProvider(
        "https://fallback.test/v2",
        api_key="fallback-key",
        webhook_secret=None,
        transport=httpx.MockTransport(handler),
        carriers=carriers,
    )


async def test_header_key_carrier_sends_its_own_header_and_host() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[])

    await provider(handler, {"MAEU": header_key()}).fetch(ref("maeu"))
    assert seen[0].url.host == "key.test"
    assert seen[0].headers["X-Carrier-Key"] == "kk"
    assert "API-Key" not in seen[0].headers


async def test_unlisted_carrier_uses_the_single_endpoint_fallback() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[])

    p = provider(handler, {"MAEU": header_key()})
    await p.fetch(ref("HLCU"))
    await p.fetch(ref(None))
    assert [(r.url.host, r.headers["API-Key"]) for r in seen] == [
        ("fallback.test", "fallback-key")
    ] * 2


async def test_oauth_basic_client_credentials_then_bearer_and_cached_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "auth.test":
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
        return httpx.Response(200, json=[])

    p = provider(handler, {"CMDU": oauth(scope="tnt.read")})
    await p.fetch(ref("CMDU"))
    await p.fetch(ref("CMDU"))
    tokens = [r for r in seen if r.url.host == "auth.test"]
    assert len(tokens) == 1
    assert tokens[0].method == "POST"
    expected = "Basic " + base64.b64encode(b"cid:csecret").decode()
    assert tokens[0].headers["authorization"] == expected
    form = parse_qs(tokens[0].content.decode())
    assert form == {"grant_type": ["client_credentials"], "scope": ["tnt.read"]}
    calls = [r for r in seen if r.url.host == "oauth.test"]
    assert [c.headers["authorization"] for c in calls] == ["Bearer tok-1"] * 2


async def test_oauth_credentials_in_the_form_when_the_carrier_wants_them_there() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "auth.test":
            return httpx.Response(200, json={"access_token": "t"})
        return httpx.Response(200, json=[])

    await provider(handler, {"CMDU": oauth(token_client_auth="body")}).fetch(ref("CMDU"))
    token = seen[0]
    assert "authorization" not in token.headers
    assert parse_qs(token.content.decode())["client_secret"] == ["csecret"]


async def test_an_expired_token_is_renewed() -> None:
    issued: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "auth.test":
            issued.append("t")
            return httpx.Response(
                200, json={"access_token": f"tok-{len(issued)}", "expires_in": 60}
            )
        return httpx.Response(200, json=[])

    p = provider(handler, {"CMDU": oauth()})
    start = datetime(2031, 1, 1, tzinfo=UTC)
    with clock.frozen_at(start):
        await p.fetch(ref("CMDU"))
        await p.fetch(ref("CMDU"))
        assert len(issued) == 1
    with clock.frozen_at(start + timedelta(seconds=45)):
        await p.fetch(ref("CMDU"))
    assert len(issued) == 2


async def test_a_401_renews_the_token_once() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "auth.test":
            calls.append("token")
            return httpx.Response(200, json={"access_token": f"tok-{calls.count('token')}"})
        calls.append(request.headers["authorization"])
        if request.headers["authorization"] == "Bearer tok-1":
            return httpx.Response(401)
        return httpx.Response(200, json=[])

    await provider(handler, {"CMDU": oauth()}).fetch(ref("CMDU"))
    assert calls == ["token", "Bearer tok-1", "token", "Bearer tok-2"]


@pytest.mark.parametrize(("status", "error"), [(401, TrackingRejectedError), (503, TrackingError)])
async def test_token_endpoint_failures(status: int, error: type[Exception]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status if request.url.host == "auth.test" else 200, json=[])

    with pytest.raises(error):
        await provider(handler, {"CMDU": oauth()}).fetch(ref("CMDU"))


async def test_token_response_without_a_token_is_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"nope": 1})

    with pytest.raises(TrackingError):
        await provider(handler, {"CMDU": oauth()}).fetch(ref("CMDU"))


async def test_no_endpoint_for_the_carrier_is_refused() -> None:
    p = DcsaTrackTraceProvider(
        "", api_key=None, webhook_secret=None, carriers={"MAEU": header_key()}
    )
    with pytest.raises(TrackingRejectedError):
        await p.fetch(ref("HLCU"))


def test_settings_reject_a_carrier_without_its_credentials() -> None:
    with pytest.raises(ValidationError):
        DcsaCarrierSettings(base_url="https://x.test/v2")
    with pytest.raises(ValidationError):
        DcsaCarrierSettings(
            base_url="https://x.test/v2", auth="oauth2_client_credentials", client_id="c"
        )
    assert DcsaCarrierSettings(base_url="https://x.test/v2", auth="none").api_key is None


def test_carriers_come_from_one_json_env_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "DCSA_TNT_CARRIERS",
        json.dumps(
            {
                "MAEU": {"base_url": "https://a.test/v2", "api_key": "k1"},
                "CMDU": {
                    "base_url": "https://b.test/v2",
                    "auth": "oauth2_client_credentials",
                    "token_url": "https://auth.test/t",
                    "client_id": "c",
                    "client_secret": "s",
                },
            }
        ),
    )
    carriers = Settings().dcsa_tnt_carriers
    assert carriers["MAEU"].api_key == SecretStr("k1")
    assert carriers["CMDU"].auth == "oauth2_client_credentials"
