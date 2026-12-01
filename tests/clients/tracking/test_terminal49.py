"""Terminal49 adapter: payload mapping to DCSA codes (synthetic fixtures shaped like the documented
payloads), webhook signatures, and the HTTP calls against a mock transport."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.clients.tracking.base import (
    SubscriptionRef,
    TrackingError,
    TrackingRejectedError,
    TrackingRequest,
    WebhookRejectedError,
)
from app.clients.tracking.terminal49 import (
    EVENT_MAP,
    FETCH_HINT_EVENTS,
    IGNORED_EVENTS,
    Included,
    Terminal49Provider,
    event_from_resource,
    parse_notification,
    shipment_estimates,
    signature_for,
    verify_signature,
)
from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    LocationRole,
    SubscriptionStatus,
    TrackingRefType,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "tracking"
SECRET = "t49-synthetic-secret"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# ---------------------------------------------------------------- mapping


EXPECTED: dict[str, tuple[str, str, str, str]] = {
    "container.transport.empty_out": ("equipment", "GTOT", "ACT", "origin"),
    "container.transport.full_in": ("equipment", "GTIN", "ACT", "origin"),
    "container.transport.vessel_loaded": ("equipment", "LOAD", "ACT", "origin"),
    "container.transport.vessel_departed": ("transport", "DEPA", "ACT", "origin"),
    "container.transport.transshipment_arrived": ("transport", "ARRI", "ACT", "transshipment"),
    "container.transport.transshipment_discharged": ("equipment", "DISC", "ACT", "transshipment"),
    "container.transport.transshipment_loaded": ("equipment", "LOAD", "ACT", "transshipment"),
    "container.transport.transshipment_departed": ("transport", "DEPA", "ACT", "transshipment"),
    "container.transport.feeder_arrived": ("transport", "ARRI", "ACT", "transshipment"),
    "container.transport.feeder_discharged": ("equipment", "DISC", "ACT", "transshipment"),
    "container.transport.feeder_loaded": ("equipment", "LOAD", "ACT", "transshipment"),
    "container.transport.feeder_departed": ("transport", "DEPA", "ACT", "transshipment"),
    "container.transport.vessel_arrived": ("transport", "ARRI", "ACT", "destination"),
    "container.transport.vessel_discharged": ("equipment", "DISC", "ACT", "destination"),
    "container.transport.full_out": ("equipment", "GTOT", "ACT", "destination"),
    "container.transport.delivered": ("equipment", "DROP", "ACT", "destination"),
    "container.transport.empty_in": ("equipment", "GTIN", "ACT", "destination"),
    "container.transport.rail_loaded": ("equipment", "LOAD", "ACT", "inland"),
    "container.transport.rail_departed": ("transport", "DEPA", "ACT", "inland"),
    "container.transport.rail_arrived": ("transport", "ARRI", "ACT", "inland"),
    "container.transport.rail_unloaded": ("equipment", "DISC", "ACT", "inland"),
    "container.transport.arrived_at_inland_destination": ("transport", "ARRI", "ACT", "inland"),
    "container.transport.estimated.vessel_departed": ("transport", "DEPA", "EST", "origin"),
    "container.transport.estimated.vessel_arrived": ("transport", "ARRI", "EST", "destination"),
    "shipment.estimated.arrival": ("transport", "ARRI", "EST", "destination"),
    "container.transport.estimated.arrived_at_inland_destination": (
        "transport",
        "ARRI",
        "EST",
        "inland",
    ),
}


def test_every_mapped_event_is_expected() -> None:
    assert set(EVENT_MAP) == set(EXPECTED)


@pytest.mark.parametrize(("name", "expected"), sorted(EXPECTED.items()))
def test_event_name_maps_to_dcsa(name: str, expected: tuple[str, str, str, str]) -> None:
    resource = {
        "id": "x1",
        "type": "transport_event",
        "attributes": {"event": name, "timestamp": "2031-03-10T18:00:00Z"},
    }
    event = event_from_resource(resource, Included([]))
    assert event is not None
    assert (
        event.event_type.value,
        event.event_code,
        event.classifier.value,
        event.location_role.value,
    ) == expected


def test_empty_and_laden_indicators() -> None:
    assert EVENT_MAP["container.transport.empty_out"].empty is EmptyIndicator.EMPTY
    assert EVENT_MAP["container.transport.empty_in"].empty is EmptyIndicator.EMPTY
    assert EVENT_MAP["container.transport.full_out"].empty is EmptyIndicator.LADEN


@pytest.mark.parametrize("name", sorted(IGNORED_EVENTS | FETCH_HINT_EVENTS | {"nonsense"}))
def test_unmapped_events_give_no_event(name: str) -> None:
    resource = {"id": "x", "attributes": {"event": name, "timestamp": "2031-03-10T18:00:00Z"}}
    assert event_from_resource(resource, Included([])) is None


@pytest.mark.parametrize(
    "attrs",
    [
        {"event": "container.transport.vessel_departed"},
        {"event": "container.transport.vessel_departed", "timestamp": "not a time"},
        {"event": "container.transport.vessel_departed", "timestamp": "2031-03-10T18:00:00"},
        {"timestamp": "2031-03-10T18:00:00Z"},
    ],
)
def test_events_without_a_usable_time_or_name_are_dropped(attrs: dict[str, Any]) -> None:
    assert event_from_resource({"id": "x", "attributes": attrs}, Included([])) is None


def test_vessel_departed_fixture_parses_into_one_dcsa_event() -> None:
    update = parse_notification(fixture("t49_vessel_departed.json"))
    assert update.notification_id == "8f3c2b1a-0000-4000-8000-00000000d001"
    assert update.event_name == "container.transport.vessel_departed"
    assert update.keys == ("shp-0001",)
    assert update.needs_fetch is False
    (event,) = update.snapshot.events
    assert event.provider_event_id == "te-0001"
    assert event.event_type is DcsaEventType.TRANSPORT
    assert event.event_code == "DEPA"
    assert event.classifier is EventClassifier.ACT
    assert event.event_at == datetime(2031, 3, 10, 18, 0, tzinfo=UTC)
    assert event.location_unlocode == "INNSA"
    assert event.location_name == "Nhava Sheva"
    assert event.location_role is LocationRole.ORIGIN
    assert (event.vessel_name, event.vessel_imo, event.voyage_no) == (
        "SYNTHETIC STAR",
        "9000001",
        "612W",
    )
    assert event.container_number == "CSQU3054383"
    assert event.raw["id"] == "te-0001"
    (position,) = update.snapshot.positions
    assert position.latitude == Decimal("18.7")
    assert position.longitude == Decimal("72.4")
    assert position.speed_knots == Decimal("14.2")
    assert position.heading_degrees == 265


def test_estimated_arrival_uses_legacy_timestamp_and_pod_fallback() -> None:
    update = parse_notification(fixture("t49_estimated_arrival.json"))
    (event,) = update.snapshot.events
    assert event.classifier is EventClassifier.EST
    assert event.event_code == "ARRI"
    assert event.location_unlocode == "DEHAM"
    assert event.event_at == datetime(2031, 4, 3, 6, 0, tzinfo=UTC)
    # Each new estimate is a new event for us, even under the same provider id.
    assert event.provider_event_id == "est-0001:2031-04-03T06:00:00+00:00"


def test_tracking_request_succeeded_links_the_provider_shipment() -> None:
    update = parse_notification(fixture("t49_tracking_request_succeeded.json"))
    assert update.snapshot.status is SubscriptionStatus.ACTIVE
    assert update.snapshot.external_ref == "shp-0001"
    assert set(update.keys) == {"tr-0001", "shp-0001"}
    assert update.snapshot.events == ()


def test_container_available_is_a_hint_with_the_last_free_day() -> None:
    update = parse_notification(fixture("t49_container_available.json"))
    assert update.needs_fetch is True
    assert update.snapshot.events == ()
    (ft,) = update.snapshot.free_time
    assert (ft.container_number, ft.pickup_last_free_day) == ("CSQU3054383", date(2031, 4, 9))


@pytest.mark.parametrize(
    "body", [b"not json", b"[]", b'{"data": {}}', b'{"data": {"id": "x", "attributes": {}}}']
)
def test_unusable_notifications_raise(body: bytes) -> None:
    with pytest.raises(ValueError, match="webhook body"):
        parse_notification(body)


def test_failed_tracking_request_carries_the_reason() -> None:
    doc = json.loads(fixture("t49_tracking_request_succeeded.json"))
    doc["data"]["attributes"]["event"] = "tracking_request.failed"
    doc["included"][0]["attributes"]["failed_reason"] = "not_found"
    update = parse_notification(json.dumps(doc).encode())
    assert update.snapshot.status is SubscriptionStatus.FAILED
    assert update.snapshot.failure_reason == "not_found"


def test_shipment_estimates_from_the_shipment_resource() -> None:
    shipment = {
        "id": "shp-9",
        "type": "shipment",
        "attributes": {
            "pol_etd_at": "2031-03-10T00:00:00Z",
            "pod_eta_at": "2031-04-01T00:00:00Z",
            "port_of_lading_locode": "INNSA",
            "port_of_discharge_locode": "DEHAM",
            "pod_vessel_name": "SYNTHETIC STAR",
        },
    }
    etd, eta = shipment_estimates(shipment)
    assert (etd.event_code, etd.location_unlocode, etd.location_role) == (
        "DEPA",
        "INNSA",
        LocationRole.ORIGIN,
    )
    assert (eta.event_code, eta.location_unlocode, eta.vessel_name) == (
        "ARRI",
        "DEHAM",
        "SYNTHETIC STAR",
    )
    assert shipment_estimates({"id": "s", "attributes": {}}) == []


def test_positions_outside_the_globe_are_dropped() -> None:
    from app.clients.tracking.terminal49 import positions_from

    included = Included(
        [
            {
                "id": "v",
                "type": "vessel",
                "attributes": {
                    "latitude": 95,
                    "longitude": 10,
                    "position_timestamp": "2031-03-10T00:00:00Z",
                },
            },
            {"id": "w", "type": "vessel", "attributes": {"latitude": 10}},
        ]
    )
    assert positions_from(included) == ()


# ---------------------------------------------------------------- signatures


def test_signature_is_hex_hmac_sha256_of_the_raw_body() -> None:
    body = fixture("t49_vessel_departed.json")
    verify_signature(SECRET, body, {"X-T49-Webhook-Signature": signature_for(SECRET, body)})


@pytest.mark.parametrize(
    ("secret", "headers"),
    [
        (SECRET, {}),
        (SECRET, {"X-T49-Webhook-Signature": "00" * 32}),
        (SECRET, {"X-T49-Webhook-Signature": signature_for("other", b"{}")}),
        (None, {"X-T49-Webhook-Signature": signature_for(SECRET, b"{}")}),
        ("", {"X-T49-Webhook-Signature": signature_for(SECRET, b"{}")}),
    ],
)
def test_bad_signatures_are_rejected(secret: str | None, headers: dict[str, str]) -> None:
    with pytest.raises(WebhookRejectedError):
        verify_signature(secret, b"{}", headers)


def test_a_changed_body_breaks_the_signature() -> None:
    body = fixture("t49_vessel_departed.json")
    sig = signature_for(SECRET, body)
    with pytest.raises(WebhookRejectedError):
        verify_signature(SECRET, body + b" ", {"x-t49-webhook-signature": sig})


# ---------------------------------------------------------------- HTTP


def provider(handler: Any, secret: str | None = SECRET) -> Terminal49Provider:
    return Terminal49Provider(
        "synthetic-key",
        webhook_secret=secret,
        base_url="https://t49.test/v2",
        transport=httpx.MockTransport(handler),
    )


async def test_subscribe_posts_a_json_api_tracking_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "data": {
                    "id": "tr-1",
                    "type": "tracking_request",
                    "attributes": {"status": "pending"},
                }
            },
        )

    ack = await provider(handler).subscribe(
        TrackingRequest(
            ref_type=TrackingRefType.BILL_OF_LADING,
            ref_value="SYNBL0000001",
            carrier_scac="SYNL",
            client_ref="sub-1",
        )
    )
    assert (ack.external_id, ack.status) == ("tr-1", SubscriptionStatus.AWAITING)
    (request,) = seen
    assert request.method == "POST"
    assert request.url.path == "/v2/tracking_requests"
    assert request.headers["Authorization"] == "Token synthetic-key"
    body = json.loads(request.content)
    assert body == {
        "data": {
            "type": "tracking_request",
            "attributes": {
                "request_type": "bill_of_lading",
                "request_number": "SYNBL0000001",
                "ref_numbers": ["sub-1"],
                "scac": "SYNL",
            },
        }
    }


async def test_subscribe_without_scac_asks_for_auto_detection() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            201, json={"data": {"id": "tr-2", "attributes": {"status": "created"}}}
        )

    ack = await provider(handler).subscribe(
        TrackingRequest(
            ref_type=TrackingRefType.CONTAINER, ref_value="CSQU3054383", client_ref="sub-2"
        )
    )
    assert ack.status is SubscriptionStatus.ACTIVE
    attrs = bodies[0]["data"]["attributes"]
    assert attrs["request_type"] == "container"
    assert attrs["auto_detect_vocc_scac"] is True
    assert "scac" not in attrs


@pytest.mark.parametrize(
    ("status", "error"),
    [(422, TrackingRejectedError), (429, TrackingError), (503, TrackingError)],
)
async def test_subscribe_errors(status: int, error: type[Exception]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"errors": [{"code": "not_recognized"}]})

    with pytest.raises(error):
        await provider(handler).subscribe(
            TrackingRequest(
                ref_type=TrackingRefType.BOOKING,
                ref_value="BK1",
                client_ref="s",
                carrier_scac="SYNL",
            )
        )


async def test_network_errors_are_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(TrackingError) as info:
        await provider(handler).fetch(
            SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_ref="s")
        )
    assert info.value.retryable is True


async def test_fetch_follows_the_tracking_request_to_its_shipment_and_events() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.url.path}?{request.url.query.decode()}")
        path = request.url.path
        if path == "/v2/tracking_requests/tr-1":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "id": "tr-1",
                        "attributes": {"status": "created"},
                        "relationships": {
                            "tracked_object": {"data": {"id": "shp-1", "type": "shipment"}}
                        },
                    }
                },
            )
        if path == "/v2/shipments/shp-1":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "id": "shp-1",
                        "type": "shipment",
                        "attributes": {
                            "pod_eta_at": "2031-04-01T00:00:00Z",
                            "port_of_discharge_locode": "DEHAM",
                        },
                    },
                    "included": [
                        {
                            "id": "c1",
                            "type": "container",
                            "attributes": {"number": "CSQU3054383", "pickup_lfd": "2031-04-09"},
                        },
                        {"id": "c2", "type": "container", "attributes": {"number": "MSKU0000001"}},
                    ],
                },
            )
        if path == "/v2/containers/c1/transport_events" and "page" not in str(request.url):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "e1",
                            "type": "transport_event",
                            "attributes": {
                                "event": "container.transport.vessel_loaded",
                                "timestamp": "2031-03-10T10:00:00Z",
                                "location_locode": "INNSA",
                            },
                            "relationships": {"vessel": {"data": {"id": "v1", "type": "vessel"}}},
                        }
                    ],
                    "included": [
                        {"id": "v1", "type": "vessel", "attributes": {"name": "SYNTHETIC STAR"}}
                    ],
                    "links": {"next": "https://t49.test/v2/containers/c1/transport_events?page=2"},
                },
            )
        if path == "/v2/containers/c1/transport_events":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "e2",
                            "attributes": {
                                "event": "container.transport.vessel_departed",
                                "timestamp": "2031-03-10T18:00:00Z",
                                "location_locode": "INNSA",
                            },
                        }
                    ],
                    "links": {},
                },
            )
        return httpx.Response(404)

    snapshot = await provider(handler).fetch(
        SubscriptionRef(
            ref_type=TrackingRefType.CONTAINER, ref_value="CSQU3054383", external_id="tr-1"
        )
    )
    assert snapshot.status is SubscriptionStatus.ACTIVE
    assert snapshot.external_ref == "shp-1"
    codes = [(e.event_code, e.classifier.value) for e in snapshot.events]
    assert codes == [("ARRI", "EST"), ("LOAD", "ACT"), ("DEPA", "ACT")]
    assert all(
        e.container_number == "CSQU3054383" for e in snapshot.events if e.classifier.value == "ACT"
    )
    assert snapshot.events[1].vessel_name == "SYNTHETIC STAR"
    # Only the tracked container's events are fetched.
    assert not any("/containers/c2" in c for c in calls)
    assert snapshot.free_time[0].pickup_last_free_day == date(2031, 4, 9)


async def test_fetch_before_the_carrier_publishes_returns_the_status_only() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"data": {"id": "tr-1", "attributes": {"status": "awaiting_manifest"}}}
        )

    snapshot = await provider(handler).fetch(
        SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B1", external_id="tr-1")
    )
    assert snapshot.status is SubscriptionStatus.AWAITING
    assert snapshot.events == ()


async def test_fetch_of_a_never_registered_subscription_is_refused() -> None:
    with pytest.raises(TrackingRejectedError):
        await provider(lambda r: httpx.Response(200)).fetch(
            SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B1")
        )


async def test_unsubscribe_stops_tracking_the_provider_shipment() -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"data": {}})

    p = provider(handler)
    await p.unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_ref="shp-1")
    )
    await p.unsubscribe(SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B"))
    assert seen == [("PATCH", "/v2/shipments/shp-1/stop_tracking")]


async def test_unsubscribe_of_an_unknown_shipment_is_fine() -> None:
    await provider(lambda r: httpx.Response(404)).unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_ref="gone")
    )


def test_provider_verifies_and_parses_webhooks() -> None:
    body = fixture("t49_vessel_departed.json")
    p = provider(lambda r: httpx.Response(200))
    p.verify_webhook(body, {"x-t49-webhook-signature": signature_for(SECRET, body)})
    assert p.parse_webhook(body).event_name == "container.transport.vessel_departed"
    assert p.name == "terminal49"
    with pytest.raises(WebhookRejectedError):
        provider(lambda r: httpx.Response(200), secret=None).verify_webhook(body, {})
