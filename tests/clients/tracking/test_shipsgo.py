"""ShipsGo adapter (#321, ADR 0415): factory and config, subscribe and fetch against a mock
transport, the movement-to-DCSA mapping table, and signed webhooks. Fixtures are synthetic, shaped
like the documented payloads; no network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.clients.tracking.base import (
    SubscriptionRef,
    TrackingError,
    TrackingRejectedError,
    TrackingRequest,
    WebhookRejectedError,
)
from app.clients.tracking.factory import build_tracking_providers
from app.clients.tracking.shipsgo import (
    MOVEMENT_MAP,
    UNKNOWN_CODE,
    ShipsGoProvider,
    event_from_movement,
    parse_notification,
    signature_for,
    verify_signature,
)
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError
from app.core.production_checks import ensure_production_config
from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    LocationRole,
    SubscriptionStatus,
    TrackingRefType,
)
from tests.core.production_config import valid

FIXTURES = Path(__file__).parent / "fixtures"
SECRET = "SUPER_LONG_AND_SECURE_SECRET_KEY"
CLIENT_REF = "11111111-2222-4333-8444-555555555555"


def fixture(name: str) -> bytes:
    return (FIXTURES / f"{name}.json").read_bytes()


def provider(handler: Any, *, secret: str | None = SECRET) -> ShipsGoProvider:
    return ShipsGoProvider(
        "synthetic-token",
        webhook_secret=secret,
        base_url="https://shipsgo.test/v2",
        transport=httpx.MockTransport(handler),
    )


def container_ref(**kw: Any) -> SubscriptionRef:
    return SubscriptionRef(
        ref_type=TrackingRefType.CONTAINER, ref_value="CSQU3054383", external_id="1001", **kw
    )


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


# ---------------------------------------------------------------- AC1


def test_ac1_factory_and_config() -> None:
    settings = _settings(
        app_env=AppEnv.TEST,
        tracking_provider="shipsgo",
        shipsgo_api_key=SecretStr("k"),
        shipsgo_webhook_secret=SecretStr("s"),
    )
    reg = build_tracking_providers(settings)
    assert reg.default_name == "shipsgo"
    assert isinstance(reg.default, ShipsGoProvider)
    assert reg.default.name == "shipsgo"
    assert settings.shipsgo_base_url == "https://api.shipsgo.com/v2"
    # No key: not registered; in tests the fake stays the default.
    assert build_tracking_providers(_settings(app_env=AppEnv.TEST)).get("shipsgo") is None
    # Production with the provider named but no key: refused at startup, naming only the variable.
    with pytest.raises(ConfigError) as err:
        ensure_production_config(valid(tracking_provider="shipsgo"))
    assert "SHIPSGO_API_KEY" in str(err.value)
    ensure_production_config(valid(tracking_provider="shipsgo", shipsgo_api_key=SecretStr("k")))


# ---------------------------------------------------------------- AC2


async def test_ac2_subscribe_and_fetch() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(200, content=fixture("shipsgo_created"))
        return httpx.Response(200, content=fixture("shipsgo_container_sailed"))

    p = provider(handler)
    ack = await p.subscribe(
        TrackingRequest(
            ref_type=TrackingRefType.CONTAINER,
            ref_value="csqu3054383",
            carrier_scac="sync",
            client_ref=CLIENT_REF,
        )
    )
    assert (ack.external_id, ack.status) == ("1001", SubscriptionStatus.AWAITING)
    post = seen[0]
    assert (post.url.path, post.headers["x-shipsgo-user-token"]) == (
        "/v2/ocean/shipments",
        "synthetic-token",
    )
    assert json.loads(post.content) == {
        "reference": CLIENT_REF,
        "carrier": "SYNC",
        "container_number": "CSQU3054383",
    }

    snap = await p.fetch(container_ref())
    assert seen[1].method == "GET"
    assert seen[1].url.path == "/v2/ocean/shipments/1001"
    assert snap.status is SubscriptionStatus.ACTIVE
    assert snap.external_ref == "1001"
    assert snap.positions == ()
    assert snap.free_time == ()
    by_key = {(e.event_code, e.classifier, e.location_unlocode): e for e in snap.events}
    sailed = by_key[("DEPA", EventClassifier.ACT, "INNSA")]
    assert sailed.event_type is DcsaEventType.TRANSPORT
    assert sailed.event_at.isoformat() == "2031-03-10T18:00:00+05:30"
    assert (sailed.vessel_name, sailed.vessel_imo, sailed.voyage_no) == (
        "SYNTHETIC STAR",
        "9000001",
        "612W",
    )
    assert sailed.container_number == "CSQU3054383"
    eta = by_key[("ARRI", EventClassifier.EST, "NLRTM")]
    assert eta.location_role is LocationRole.DESTINATION
    # The carrier's predicted arrival (route) and the ARRV estimate are both kept.
    etas = [e for e in snap.events if e.event_code == "ARRI" and e.location_unlocode == "NLRTM"]
    assert len(etas) == 2
    assert len({e.provider_event_id for e in snap.events}) == len(snap.events)


async def test_subscribe_booking_bl_duplicates_and_errors() -> None:
    seen: list[httpx.Request] = []

    def duplicate(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            409,
            json={"message": "ALREADY_EXISTS", "shipment": {"id": 1001, "reference": CLIENT_REF}},
        )

    ack = await provider(duplicate).subscribe(
        TrackingRequest(
            ref_type=TrackingRefType.BILL_OF_LADING, ref_value="SYN/BL-1", client_ref="ab"
        )
    )
    assert ack.external_id == "1001"
    assert json.loads(seen[0].content) == {"booking_number": "SYN/BL-1"}

    req = TrackingRequest(
        ref_type=TrackingRefType.BOOKING, ref_value="SYNBK1", client_ref=CLIENT_REF
    )
    for status, error in (
        (422, TrackingRejectedError),
        (404, TrackingRejectedError),
        (402, TrackingError),
        (429, TrackingError),
        (500, TrackingError),
    ):
        with pytest.raises(error) as err:
            await provider(lambda r, s=status: httpx.Response(s, json={"message": "X"})).subscribe(
                req
            )
        assert (status in (422, 404)) == isinstance(err.value, TrackingRejectedError)
    with pytest.raises(TrackingRejectedError):
        await provider(duplicate).subscribe(
            TrackingRequest(
                ref_type=TrackingRefType.BOOKING, ref_value="bad value!", client_ref="x"
            )
        )

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(TrackingError):
        await provider(broken).fetch(container_ref())
    with pytest.raises(TrackingRejectedError):
        await provider(duplicate).fetch(
            SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="CSQU3054383")
        )


async def test_fetch_new_shipment_is_awaiting_and_filters_other_containers() -> None:
    p = provider(lambda r: httpx.Response(200, content=fixture("shipsgo_inprogress")))
    snap = await p.fetch(container_ref())
    assert snap.status is SubscriptionStatus.AWAITING
    assert snap.events == ()

    full = provider(lambda r: httpx.Response(200, content=fixture("shipsgo_container_sailed")))
    other = SubscriptionRef(
        ref_type=TrackingRefType.CONTAINER, ref_value="TEMU6079713", external_id="1001"
    )
    assert [e for e in (await full.fetch(other)).events if e.container_number] == []


async def test_untracked_is_failed_and_unsubscribe() -> None:
    body = json.loads(fixture("shipsgo_inprogress"))
    body["shipment"]["status"] = "UNTRACKED"
    snap = await provider(lambda r: httpx.Response(200, json=body)).fetch(container_ref())
    assert snap.status is SubscriptionStatus.FAILED
    assert snap.failure_reason

    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(404 if len(calls) == 2 else 200, json={"message": "SUCCESS"})

    p = provider(handler)
    await p.unsubscribe(container_ref())
    await p.unsubscribe(container_ref(external_ref="1002"))  # already gone: fine
    await p.unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="CSQU3054383")
    )  # never registered: no call
    assert calls == [("DELETE", "/v2/ocean/shipments/1001"), ("DELETE", "/v2/ocean/shipments/1002")]
    with pytest.raises(TrackingError):
        await provider(lambda r: httpx.Response(403, json={"message": "FORBIDDEN"})).unsubscribe(
            container_ref()
        )


# ---------------------------------------------------------------- AC3

# Every documented `movements[].event` value -> (type, code, role at the end ports, empty).
DOCUMENTED = {
    "EMSH": ("equipment", "GTOT", "origin", EmptyIndicator.EMPTY),
    "GTIN": ("equipment", "GTIN", "origin", EmptyIndicator.LADEN),
    "LOAD": ("equipment", "LOAD", "origin", EmptyIndicator.LADEN),
    "DEPA": ("transport", "DEPA", "origin", None),
    "ARRV": ("transport", "ARRI", "destination", None),
    "DISC": ("equipment", "DISC", "destination", EmptyIndicator.LADEN),
    "GTOT": ("equipment", "GTOT", "destination", EmptyIndicator.LADEN),
    "EMRT": ("equipment", "GTIN", "destination", EmptyIndicator.EMPTY),
}
ROUTE = {
    "port_of_loading": {"location": {"code": "INNSA"}},
    "port_of_discharge": {"location": {"code": "NLRTM"}},
}


def movement(event: str, **kw: Any) -> dict[str, Any]:
    return {
        "event": event,
        "status": "ACT",
        "location": {"code": "INNSA", "name": "NHAVA SHEVA"},
        "timestamp": "2031-03-10T18:00:00+05:30",
        **kw,
    }


def test_ac3_status_mapping_table() -> None:
    assert set(MOVEMENT_MAP) == set(DOCUMENTED)
    for name, (etype, code, role, empty) in DOCUMENTED.items():
        port = "NLRTM" if role == "destination" else "INNSA"
        event = event_from_movement(
            "1001", "CSQU3054383", movement(name, location={"code": port}), ROUTE
        )
        assert event is not None
        assert (event.event_type.value, event.event_code, event.location_role.value) == (
            etype,
            code,
            role,
        ), name
        assert event.empty_indicator == empty
        assert event.source_event == name
        assert event.raw["movement"]
    for name in ("LOAD", "DEPA", "ARRV", "DISC"):
        mid = event_from_movement("1", None, movement(name, location={"code": "SGSIN"}), ROUTE)
        assert mid is not None
        assert mid.location_role is LocationRole.TRANSSHIPMENT
        no_route = event_from_movement("1", None, movement(name, location={"code": "SGSIN"}), {})
        assert no_route is not None
        assert no_route.location_role is LocationRole.UNKNOWN


def test_ac3_estimates_actuals_unknowns_and_idempotency() -> None:
    est = movement("DEPA", status="EST")
    act = movement("DEPA")
    e1 = event_from_movement("1", "C", est, ROUTE)
    e2 = event_from_movement("1", "C", est, ROUTE)
    assert e1 == e2  # same movement -> same event and id
    assert e1 is not None
    assert e1.classifier is EventClassifier.EST
    moved = event_from_movement("1", "C", {**est, "timestamp": "2031-03-11T18:00:00+05:30"}, ROUTE)
    assert moved is not None
    assert moved.provider_event_id != e1.provider_event_id
    a1 = event_from_movement("1", "C", act, ROUTE)
    a2 = event_from_movement("1", "C", {**act, "timestamp": "2031-03-10T19:00:00+05:30"}, ROUTE)
    assert a1 is not None
    assert a2 is not None
    assert a1.provider_event_id == a2.provider_event_id
    assert a1.provider_event_id != e1.provider_event_id

    # An event ShipsGo adds later is kept as a raw event, not dropped.
    unknown = event_from_movement("1", "C", movement("CUST"), ROUTE)
    assert unknown is not None
    assert (unknown.event_type, unknown.event_code) == (DcsaEventType.SHIPMENT, UNKNOWN_CODE)
    assert unknown.source_event == "CUST"
    assert unknown.raw["movement"]["event"] == "CUST"
    # Without a usable time there is nothing to store.
    for bad in ({"timestamp": "soon"}, {"timestamp": "2031-03-10T18:00:00"}, {"event": None}):
        assert event_from_movement("1", "C", {**movement("DEPA"), **bad}, ROUTE) is None


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("NEW", SubscriptionStatus.AWAITING),
        ("INPROGRESS", SubscriptionStatus.AWAITING),
        ("BOOKED", SubscriptionStatus.ACTIVE),
        ("LOADED", SubscriptionStatus.ACTIVE),
        ("SAILING", SubscriptionStatus.ACTIVE),
        ("ARRIVED", SubscriptionStatus.ACTIVE),
        ("DISCHARGED", SubscriptionStatus.ACTIVE),
        ("UNTRACKED", SubscriptionStatus.FAILED),
        ("SOMETHING_NEW", SubscriptionStatus.ACTIVE),
    ],
)
async def test_ac3_shipment_status_mapping(status: str, expected: SubscriptionStatus) -> None:
    body = json.loads(fixture("shipsgo_container_sailed"))
    body["shipment"]["status"] = status
    snap = await provider(lambda r: httpx.Response(200, json=body)).fetch(container_ref())
    assert snap.status is expected


# ---------------------------------------------------------------- AC4


def test_ac4_webhooks() -> None:
    p = provider(lambda r: httpx.Response(200))
    # ShipsGo's published test vector for the signature.
    vector = b'{"message":"You shall not pass!"}'
    assert (
        signature_for(SECRET, vector)
        == "9527e0c9463e6f5b01a0af50aecb4658ff50c6b25d3efa8e5c8dea7e4b763772"
    )
    body = fixture("shipsgo_webhook_updated")
    good = {"X-Shipsgo-Webhook-Signature": signature_for(SECRET, body)}
    p.verify_webhook(body, good)
    p.verify_webhook(
        body, {"x-shipsgo-webhook-signature": good["X-Shipsgo-Webhook-Signature"].upper()}
    )
    for headers in (
        {},
        {"X-Shipsgo-Webhook-Signature": ""},
        {"X-Shipsgo-Webhook-Signature": "0" * 64},
        {"X-Shipsgo-Webhook-Signature": signature_for("other", body)},
    ):
        with pytest.raises(WebhookRejectedError):
            p.verify_webhook(body, headers)
    with pytest.raises(WebhookRejectedError):  # tampered body
        p.verify_webhook(body + b" ", good)
    with pytest.raises(WebhookRejectedError):  # no secret configured: never accepted
        provider(lambda r: httpx.Response(200), secret=None).verify_webhook(body, good)
    with pytest.raises(WebhookRejectedError):
        verify_signature("", body, good)

    update = p.parse_webhook(body)
    assert update.notification_id == "00000000-0000-4000-8000-0000000d0001"
    assert update.event_name == "OCEAN.SHIPMENTS.SHIPMENT_UPDATED"
    assert update.keys == ("1001",)
    assert update.needs_fetch is False
    assert update.snapshot.status is SubscriptionStatus.ACTIVE
    sailed = [
        e
        for e in update.snapshot.events
        if e.event_code == "DEPA" and e.location_unlocode == "INNSA"
    ]
    assert [e.classifier for e in sailed] == [EventClassifier.ACT]

    gone = p.parse_webhook(fixture("shipsgo_webhook_deleted"))
    assert gone.snapshot.status is SubscriptionStatus.STOPPED
    assert gone.snapshot.events == ()
    assert gone.keys == ("1001",)


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b"{}",
        json.dumps({"event": {"id": "x"}, "shipment": {"id": 1}}).encode(),
        json.dumps({"event": {"name": "OCEAN.SHIPMENTS.SHIPMENT_UPDATED"}}).encode(),
    ],
)
def test_unusable_webhooks_raise_value_error(body: bytes) -> None:
    with pytest.raises(ValueError, match="webhook body"):
        parse_notification(body)


def test_air_webhooks_are_not_ingested() -> None:
    with pytest.raises(ValueError, match="not an ocean shipment event"):
        parse_notification(fixture("shipsgo_webhook_air"))


def test_a_bare_updated_shipment_asks_for_a_fetch() -> None:
    body = json.dumps(
        {
            "event": {"id": "e1", "name": "OCEAN.SHIPMENTS.SHIPMENT_UPDATED"},
            "shipment": {"id": 5, "status": "BOOKED", "route": None, "containers": []},
        }
    ).encode()
    update = parse_notification(body)
    assert update.needs_fetch is True
    assert update.snapshot.events == ()
