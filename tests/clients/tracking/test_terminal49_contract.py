"""Terminal49 contract tests (#320): the adapter against the payloads in Terminal49's own docs.

The fixtures under `fixtures/` are the documented examples (OpenAPI 0.2.0 response examples and the
"Webhook event examples" page, both read on 2026-12-06) with container, bill of lading, seal,
vessel and customer values replaced by synthetic ones. No network: `httpx.MockTransport`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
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
    Terminal49Provider,
    event_from_resource,
    parse_notification,
    verify_signature,
)
from app.core.shipment_constants import DCSA_EVENT_CODES, MilestoneCode
from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    LocationRole,
    SubscriptionStatus,
    TrackingRefType,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SECRET = "synthetic-webhook-secret"
BY_CODE = {code: milestone for milestone, code in DCSA_EVENT_CODES.items()}


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


WEBHOOKS: dict[str, Any] = load("t49_webhook_examples.json")


def milestone_of(
    code: str, role: LocationRole, empty: EmptyIndicator | None
) -> MilestoneCode | None:
    """The shipment milestone an event stands for (the rules of `milestones_from`, per event)."""
    if code in ("ARRI", "DISC") and role is LocationRole.TRANSSHIPMENT:
        return MilestoneCode.TRANSHIPMENT
    if code == "DROP" and role is LocationRole.DESTINATION:
        return MilestoneCode.DELIVERED
    if role is LocationRole.ORIGIN and code == "GTOT" and empty is EmptyIndicator.EMPTY:
        return MilestoneCode.EMPTY_PICKUP
    if role is LocationRole.ORIGIN and code == "GTIN" and empty is EmptyIndicator.LADEN:
        return MilestoneCode.GATE_IN
    if role in (LocationRole.ORIGIN, LocationRole.DESTINATION):
        if role is LocationRole.DESTINATION and code in ("GTOT", "GTIN"):
            return None
        return BY_CODE.get(code)
    return None


T, E = DcsaEventType.TRANSPORT, DcsaEventType.EQUIPMENT
ACT, EST = EventClassifier.ACT, EventClassifier.EST
ORIG, TRANS, DEST, INL = (
    LocationRole.ORIGIN,
    LocationRole.TRANSSHIPMENT,
    LocationRole.DESTINATION,
    LocationRole.INLAND,
)

# Documented webhook -> (event type, code, classifier, role, milestone) of the one event it carries.
EXPECTED: dict[
    str, tuple[DcsaEventType, str, EventClassifier, LocationRole, MilestoneCode | None]
] = {
    "container.transport.empty_out": (E, "GTOT", ACT, ORIG, MilestoneCode.EMPTY_PICKUP),
    "container.transport.full_in": (E, "GTIN", ACT, ORIG, MilestoneCode.GATE_IN),
    "container.transport.vessel_loaded": (E, "LOAD", ACT, ORIG, MilestoneCode.LOADED),
    "container.transport.vessel_departed": (T, "DEPA", ACT, ORIG, MilestoneCode.SAILED),
    "container.transport.transshipment_arrived": (
        T,
        "ARRI",
        ACT,
        TRANS,
        MilestoneCode.TRANSHIPMENT,
    ),
    "container.transport.transshipment_discharged": (
        E,
        "DISC",
        ACT,
        TRANS,
        MilestoneCode.TRANSHIPMENT,
    ),
    "container.transport.transshipment_loaded": (E, "LOAD", ACT, TRANS, None),
    "container.transport.transshipment_departed": (T, "DEPA", ACT, TRANS, None),
    "container.transport.vessel_arrived": (T, "ARRI", ACT, DEST, MilestoneCode.ARRIVED),
    "container.transport.vessel_discharged": (E, "DISC", ACT, DEST, MilestoneCode.DISCHARGED),
    "container.transport.full_out": (E, "GTOT", ACT, DEST, None),
    "container.transport.empty_in": (E, "GTIN", ACT, DEST, None),
    "container.transport.rail_loaded": (E, "LOAD", ACT, INL, None),
    "container.transport.rail_departed": (T, "DEPA", ACT, INL, None),
    "container.transport.rail_arrived": (T, "ARRI", ACT, INL, None),
    "container.transport.rail_unloaded": (E, "DISC", ACT, INL, None),
    "container.transport.arrived_at_inland_destination": (T, "ARRI", ACT, INL, None),
    "container.transport.estimated.vessel_departed": (T, "DEPA", EST, ORIG, MilestoneCode.SAILED),
    "container.transport.estimated.vessel_arrived": (T, "ARRI", EST, DEST, MilestoneCode.ARRIVED),
    "container.transport.estimated.arrived_at_inland_destination": (T, "ARRI", EST, INL, None),
    "shipment.estimated.arrival": (T, "ARRI", EST, DEST, MilestoneCode.ARRIVED),
}
# Documented webhooks that carry no event of ours: bookkeeping, or a hint to fetch the details.
NO_EVENT = {
    "tracking_request.succeeded",
    "tracking_request.failed",
    "tracking_request.awaiting_manifest",
    "tracking_request.tracking_stopped",
    "container.transport.vessel_berthed",
    "container.transport.available",
    "container.transport.not_available",
    "container.transport.delivered",
    "container.created",
    "container.updated",
    "container.pod_terminal_changed",
    "container.pickup_lfd.changed",
    "container.pickup_lfd_terminal.changed",
    "container.pickup_lfd_rail.changed",
    "container.pickup_appointment.changed",
}


def test_every_documented_webhook_is_accounted_for() -> None:
    assert set(WEBHOOKS) == set(EXPECTED) | NO_EVENT


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_documented_transport_event_webhooks_become_provider_events(name: str) -> None:
    update = parse_notification(json.dumps(WEBHOOKS[name]).encode())
    event_type, code, classifier, role, milestone = EXPECTED[name]
    (event,) = update.snapshot.events
    assert update.event_name == name
    assert update.notification_id == WEBHOOKS[name]["data"]["id"]
    assert (event.event_type, event.event_code, event.classifier) == (event_type, code, classifier)
    assert event.location_role is role
    assert event.source_event == name
    assert event.event_at.tzinfo is not None
    assert milestone_of(event.event_code, event.location_role, event.empty_indicator) == milestone
    assert update.snapshot.status is SubscriptionStatus.ACTIVE


@pytest.mark.parametrize(
    "name", sorted(NO_EVENT - {n for n in NO_EVENT if "tracking_request" in n})
)
def test_documented_container_webhooks_without_an_event_ask_for_a_fetch(name: str) -> None:
    update = parse_notification(json.dumps(WEBHOOKS[name]).encode())
    assert update.snapshot.events == ()
    assert update.needs_fetch


def test_documented_tracking_request_webhooks_carry_status_and_keys() -> None:
    want = {
        "tracking_request.succeeded": SubscriptionStatus.ACTIVE,
        "tracking_request.failed": SubscriptionStatus.FAILED,
        "tracking_request.awaiting_manifest": SubscriptionStatus.AWAITING,
        "tracking_request.tracking_stopped": SubscriptionStatus.STOPPED,
    }
    for name, status in want.items():
        update = parse_notification(json.dumps(WEBHOOKS[name]).encode())
        reference = WEBHOOKS[name]["data"]["relationships"]["reference_object"]["data"]["id"]
        assert update.snapshot.status is status
        assert reference in update.keys
    failed = parse_notification(json.dumps(WEBHOOKS["tracking_request.failed"]).encode())
    assert failed.snapshot.failure_reason == "not_found"
    ok = parse_notification(json.dumps(WEBHOOKS["tracking_request.succeeded"]).encode())
    assert ok.snapshot.external_ref is not None


def test_the_documented_eta_notification_is_a_new_estimate_each_time() -> None:
    body = WEBHOOKS["shipment.estimated.arrival"]
    first = parse_notification(json.dumps(body).encode()).snapshot.events[0]
    moved = json.loads(json.dumps(body))
    for item in moved["included"]:
        if item["type"] == "estimated_event":
            item["attributes"]["estimated_timestamp"] = "2022-11-03T14:00:00Z"
    second = parse_notification(json.dumps(moved).encode()).snapshot.events[0]
    assert first.provider_event_id != second.provider_event_id
    estimate_id = next(i["id"] for i in body["included"] if i["type"] == "estimated_event")
    assert first.provider_event_id.startswith(estimate_id)
    assert second.event_at == datetime(2022, 11, 3, 14, tzinfo=UTC)


# ------------------------------------------------------------ documented REST examples


def provider(handler: Any, secret: str | None = SECRET) -> Terminal49Provider:
    return Terminal49Provider(
        "synthetic-key",
        webhook_secret=secret,
        base_url="https://t49.test/v2",
        transport=httpx.MockTransport(handler),
    )


async def test_documented_tracking_request_response_is_read() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=load("t49_tracking_request_created.json"))

    ack = await provider(handler).subscribe(
        TrackingRequest(
            ref_type=TrackingRefType.BILL_OF_LADING,
            ref_value="SYNBL000023",
            carrier_scac="MSCU",
            client_ref="sub-1",
        )
    )
    created = load("t49_tracking_request_created.json")["data"]
    assert (ack.external_id, ack.status) == (created["id"], SubscriptionStatus.AWAITING)
    (request,) = seen
    assert (request.method, request.url.path) == ("POST", "/v2/tracking_requests")
    # The OpenAPI document declares application/json as the only media type.
    assert request.headers["content-type"] == "application/json"
    assert request.headers["authorization"] == "Token synthetic-key"
    body = json.loads(request.content)["data"]
    assert body["type"] == "tracking_request"
    assert body["attributes"] == {
        "request_type": "bill_of_lading",
        "request_number": "SYNBL000023",
        "ref_numbers": ["sub-1"],
        "scac": "MSCU",
    }


async def test_a_duplicate_ends_as_a_failed_tracking_request_not_an_http_error() -> None:
    failed = load("t49_tracking_request_created.json")
    failed["data"]["attributes"].update({"status": "failed", "failed_reason": "duplicate"})
    ack = await provider(lambda r: httpx.Response(201, json=failed)).subscribe(
        TrackingRequest(
            ref_type=TrackingRefType.CONTAINER, ref_value="SYNU0000001", client_ref="sub-2"
        )
    )
    assert (ack.status, ack.failure_reason) == (SubscriptionStatus.FAILED, "duplicate")


async def test_fetch_walks_the_documented_tracking_request_shipment_and_events() -> None:
    requests_seen: list[tuple[str, str, dict[str, str]]] = []
    shipment = load("t49_shipment.json")
    events = load("t49_transport_events.json")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        requests_seen.append((request.method, path, dict(request.url.params)))
        if path.startswith("/v2/tracking_requests/"):
            return httpx.Response(200, json=load("t49_tracking_request_created_status.json"))
        if path.startswith("/v2/shipments/"):
            return httpx.Response(200, json=shipment)
        if path.endswith("/transport_events"):
            return httpx.Response(200, json=events)
        return httpx.Response(404)

    snap = await provider(handler).fetch(
        SubscriptionRef(
            ref_type=TrackingRefType.BILL_OF_LADING,
            ref_value="SYNBL000023",
            external_id="ba4cb904-827f-4038-8e31-1e92b3356218",
        )
    )
    assert snap.status is SubscriptionStatus.ACTIVE
    assert snap.external_ref == "eb6f218a-0b4a-47f9-8ef9-759aa5e0ea83"
    by_code = {(e.event_code, e.location_role) for e in snap.events}
    # The two documented events without a timestamp are not usable; the other four are.
    assert by_code == {
        ("GTOT", DEST),
        ("DISC", DEST),
        ("ARRI", DEST),
        ("GTIN", DEST),
    }
    assert all(e.container_number == "SYNU0000019" for e in snap.events)
    transport = [r for r in requests_seen if r[1].endswith("/transport_events")]
    # `include` takes the documented transport_event relationships.
    assert transport[0][2] == {"include": "vessel,location"}
    assert any(
        r[1].endswith("/tracking_requests/ba4cb904-827f-4038-8e31-1e92b3356218")
        for r in requests_seen
    )


def test_the_documented_container_resource_has_a_number_we_can_match() -> None:
    attrs = load("t49_container.json")["data"]["attributes"]
    assert attrs["number"] == "SYNU0000019"
    assert attrs["pod_discharged_at"] is not None


def test_a_withdrawn_transport_event_is_never_recorded() -> None:
    # GET /containers/{id}/transport_events also lists events Terminal49 withdrew (`invalidated_at`).
    item = load("t49_transport_events.json")["data"][3]
    from app.clients.tracking.terminal49 import Included

    assert event_from_resource(item, Included([])) is not None
    item["attributes"]["invalidated_at"] = "2020-05-15T00:00:00Z"
    assert event_from_resource(item, Included([])) is None


# ------------------------------------------------------------ cancel / stop


async def test_a_pending_request_is_cancelled_with_the_documented_endpoint() -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={})

    await provider(handler).unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_id="tr-1")
    )
    assert seen == [("PATCH", "/v2/tracking_requests/tr-1/cancel")]


async def test_a_request_that_can_no_longer_be_cancelled_stops_its_shipment_instead() -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path.endswith("/cancel"):
            return httpx.Response(422, json={"errors": ["not cancellable"]})
        if request.url.path.startswith("/v2/tracking_requests/"):
            return httpx.Response(200, json=load("t49_tracking_request_created_status.json"))
        return httpx.Response(200, json={"data": {}})

    await provider(handler).unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_id="tr-1")
    )
    assert seen == [
        ("PATCH", "/v2/tracking_requests/tr-1/cancel"),
        ("GET", "/v2/tracking_requests/tr-1"),
        ("PATCH", "/v2/shipments/eb6f218a-0b4a-47f9-8ef9-759aa5e0ea83/stop_tracking"),
    ]


async def test_cancel_failures_are_retryable_and_an_unknown_id_is_not_an_error() -> None:
    ref = SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_id="tr-1")
    # The documented answer for an unknown id is a 500, which the worker retries.
    with pytest.raises(TrackingError):
        await provider(lambda r: httpx.Response(500)).unsubscribe(ref)
    await provider(lambda r: httpx.Response(404)).unsubscribe(ref)

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(TrackingError):
        await provider(boom).unsubscribe(ref)


async def test_a_422_for_a_request_with_no_shipment_is_left_alone() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/cancel"):
            return httpx.Response(422, json={"errors": ["x"]})
        return httpx.Response(200, json={"data": {"id": "tr-1", "attributes": {}}})

    await provider(handler).unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_id="tr-1")
    )


async def test_a_rejected_stop_is_reported() -> None:
    with pytest.raises(TrackingRejectedError):
        await provider(lambda r: httpx.Response(422, json={})).unsubscribe(
            SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="B", external_ref="s-1")
        )


# ------------------------------------------------------------ signatures (AC3)


def documented_signature(raw_body: bytes, secret: str) -> str:
    """The Python verification snippet of Terminal49's "Set up webhooks" guide, verbatim."""
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def test_a_documented_webhook_with_its_documented_signature_is_accepted() -> None:
    body = json.dumps(WEBHOOKS["container.transport.vessel_departed"]).encode()
    header = {"X-T49-Webhook-Signature": documented_signature(body, SECRET)}
    provider(lambda r: httpx.Response(200)).verify_webhook(body, header)
    verify_signature(SECRET, body, {k.lower(): v for k, v in header.items()})


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-T49-Webhook-Signature": ""},
        {"X-T49-Webhook-Signature": "abc123"},
        {"X-T49-Webhook-Signature": "sha256=deadbeef"},
        {"X-Other": "x"},
    ],
)
def test_a_bad_or_missing_signature_is_rejected(headers: dict[str, str]) -> None:
    body = json.dumps(WEBHOOKS["container.transport.vessel_departed"]).encode()
    with pytest.raises(WebhookRejectedError):
        provider(lambda r: httpx.Response(200)).verify_webhook(body, headers)


def test_a_signature_by_another_secret_or_over_another_body_is_rejected() -> None:
    body = json.dumps(WEBHOOKS["container.transport.vessel_departed"]).encode()
    p = provider(lambda r: httpx.Response(200))
    with pytest.raises(WebhookRejectedError):
        p.verify_webhook(body, {"X-T49-Webhook-Signature": documented_signature(body, "other")})
    with pytest.raises(WebhookRejectedError):
        p.verify_webhook(
            body + b"\n", {"X-T49-Webhook-Signature": documented_signature(body, SECRET)}
        )
    with pytest.raises(WebhookRejectedError):
        provider(lambda r: httpx.Response(200), secret=None).verify_webhook(
            body, {"X-T49-Webhook-Signature": documented_signature(body, SECRET)}
        )
