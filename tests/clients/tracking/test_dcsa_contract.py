"""DCSA Track & Trace contract tests (#320).

`fixtures/dcsa_event_examples.json` is built from the `example` values of the DCSA Track & Trace
2.2.0 OpenAPI (SwaggerHub dcsaorg/DCSA_TNT 2.2.0, EVENT_DOMAIN 1.0.4, read 2026-12-06): the spec
has per-field examples but no whole-event example, so each event takes every field's documented
example. Equipment and vessel values are synthetic. No network.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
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
from app.clients.tracking.dcsa import DcsaTrackTraceProvider, event_from_dcsa
from app.core.config import DcsaCarrierSettings
from app.core.shipment_constants import DCSA_EVENT_CODES, MilestoneCode
from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    SubscriptionStatus,
    TrackingRefType,
)

EXAMPLES: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "dcsa_event_examples.json").read_text()
)
BY_CODE = {code: milestone for milestone, code in DCSA_EVENT_CODES.items()}
SECRET = "synthetic-dcsa-secret"


def test_the_documented_transport_event_parses() -> None:
    e = event_from_dcsa(EXAMPLES["transportEvent"])
    assert e is not None
    assert (e.event_type, e.event_code, e.classifier) == (
        DcsaEventType.TRANSPORT,
        "ARRI",
        EventClassifier.ACT,
    )
    assert BY_CODE[e.event_code] is MilestoneCode.ARRIVED
    assert e.provider_event_id == "3cecb101-7a1a-43a4-9d62-e88a131651e2"
    assert e.event_at.utcoffset() is not None
    assert (e.location_unlocode, e.voyage_no) == ("FRPAR", "2103S")
    # The spec types the IMO number as a string but its example is a number.
    assert (e.vessel_name, e.vessel_imo) == ("SYNTHETIC STAR", "9000001")


def test_the_documented_equipment_event_parses_as_an_estimate() -> None:
    e = event_from_dcsa(EXAMPLES["equipmentEvent"])
    assert e is not None
    assert (e.event_type, e.event_code, e.classifier) == (
        DcsaEventType.EQUIPMENT,
        "LOAD",
        EventClassifier.EST,
    )
    assert BY_CODE[e.event_code] is MilestoneCode.LOADED
    assert e.empty_indicator is EmptyIndicator.EMPTY
    assert e.container_number == "SYNU0000001"
    assert e.location_unlocode == "FRPAR"
    # An estimate is keyed by its time as well.
    assert e.provider_event_id.startswith("3cecb101-7a1a-43a4-9d62-e88a131651e2:")


def test_the_documented_shipment_event_is_outside_the_stored_subset() -> None:
    # The example code is DRFT (draft); we store only RECE, CONF, ISSU, PENU, REJE, CANC.
    assert EXAMPLES["shipmentEvent"]["shipmentEventTypeCode"] == "DRFT"
    assert event_from_dcsa(EXAMPLES["shipmentEvent"]) is None
    confirmed = {**EXAMPLES["shipmentEvent"], "shipmentEventTypeCode": "CONF"}
    e = event_from_dcsa(confirmed)
    assert e is not None
    assert (e.event_type, e.event_code) == (DcsaEventType.SHIPMENT, "CONF")


@pytest.mark.parametrize(
    ("code", "milestone"),
    [
        ("DEPA", MilestoneCode.SAILED),
        ("ARRI", MilestoneCode.ARRIVED),
        ("LOAD", MilestoneCode.LOADED),
        ("DISC", MilestoneCode.DISCHARGED),
        ("GTIN", MilestoneCode.GATE_IN),
        ("STUF", MilestoneCode.STUFFED),
    ],
)
def test_documented_codes_map_to_milestones(code: str, milestone: MilestoneCode) -> None:
    assert BY_CODE[code] is milestone


def dcsa(
    handler: Any, *, carriers: dict[str, DcsaCarrierSettings] | None = None
) -> DcsaTrackTraceProvider:
    return DcsaTrackTraceProvider(
        "https://carrier.test/dcsa/tnt/v2",
        api_key="k",
        webhook_secret=SECRET,
        transport=httpx.MockTransport(handler),
        carriers=carriers,
    )


def test_a_documented_callback_is_verified_and_routed_by_its_document_references() -> None:
    body = json.dumps([EXAMPLES["transportEvent"], EXAMPLES["equipmentEvent"]]).encode()
    sig = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    p = dcsa(lambda r: httpx.Response(204))
    p.verify_webhook(body, {"Notification-Signature": f"sha256={sig}"})
    update = p.parse_webhook(body)
    assert [e.event_code for e in update.snapshot.events] == ["ARRI", "LOAD"]
    # BKG and TRD references and the equipment reference identify the subscription.
    assert "booking:ABC123123123" in update.keys
    assert "bill_of_lading:85943567-eedb-98d3-f4ed-aed697474ed4" in update.keys
    assert "container:SYNU0000001" in update.keys


def test_the_secret_is_the_documented_base64_value_either_way_round() -> None:
    body = b"[]"
    raw = SECRET.encode()
    for key in (raw, base64.b64encode(raw)):
        sig = hmac.new(key, body, hashlib.sha256).hexdigest()
        dcsa(lambda r: httpx.Response(204)).verify_webhook(
            body, {"notification-signature": f"sha256={sig}"}
        )
    with pytest.raises(WebhookRejectedError):
        dcsa(lambda r: httpx.Response(204)).verify_webhook(
            body, {"Notification-Signature": "sha256=" + "0" * 64}
        )


async def test_polling_uses_the_documented_parameters_and_pages() -> None:
    seen: list[httpx.Request] = []
    page1 = [EXAMPLES["transportEvent"]]
    page2 = [{**EXAMPLES["equipmentEvent"], "eventID": "e2"}]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "cursor" not in request.url.params:
            return httpx.Response(
                200, json=page1, headers={"Next-Page": "fE9mZnNldHw9NSZsaW1pdD01"}
            )
        return httpx.Response(200, json=page2)

    for ref_type, param in [
        (TrackingRefType.BOOKING, "carrierBookingReference"),
        (TrackingRefType.BILL_OF_LADING, "transportDocumentReference"),
        (TrackingRefType.CONTAINER, "equipmentReference"),
    ]:
        seen.clear()
        snap = await dcsa(handler).fetch(SubscriptionRef(ref_type=ref_type, ref_value="REF1"))
        assert [e.event_code for e in snap.events] == ["ARRI", "LOAD"]
        assert seen[0].url.path == "/dcsa/tnt/v2/events"
        assert seen[0].url.params[param] == "REF1"
        assert seen[0].url.params["limit"] == "100"
        assert seen[1].url.params["cursor"] == "fE9mZnNldHw9NSZsaW1pdD01"
        assert seen[1].url.params[param] == "REF1"


async def test_a_next_page_url_is_followed_as_is() -> None:
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if len(urls) == 1:
            return httpx.Response(
                200,
                json=[],
                headers={"Next-Page": "https://carrier.test/dcsa/tnt/v2/events?cursor=x"},
            )
        return httpx.Response(200, json=[EXAMPLES["transportEvent"]])

    snap = await dcsa(handler).fetch(
        SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="C1")
    )
    assert urls[1] == "https://carrier.test/dcsa/tnt/v2/events?cursor=x"
    assert len(snap.events) == 1


def push_carrier() -> DcsaCarrierSettings:
    return DcsaCarrierSettings(
        base_url="https://carrier.test/dcsa/tnt/v2",
        api_key=SecretStr("k"),
        callback_url="https://app.test/webhooks/tracking/dcsa",
        webhook_secret=SecretStr(SECRET),
    )


async def test_subscribe_posts_the_documented_subscription_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"subscriptionID": "sub-1"})

    ack = await dcsa(handler, carriers={"MAEU": push_carrier()}).subscribe(
        TrackingRequest(
            ref_type=TrackingRefType.BOOKING,
            ref_value="BKG1",
            carrier_scac="maeu",
            client_ref="s1",
        )
    )
    assert (ack.external_id, ack.status) == ("booking:BKG1", SubscriptionStatus.ACTIVE)
    (request,) = seen
    assert (request.method, request.url.path) == ("POST", "/dcsa/tnt/v2/event-subscriptions")
    body = json.loads(request.content)
    assert body == {
        "callbackUrl": "https://app.test/webhooks/tracking/dcsa",
        "secret": base64.b64encode(SECRET.encode()).decode(),
        "carrierBookingReference": "BKG1",
    }


async def test_subscribe_refusals_and_polling_only_carriers() -> None:
    req = TrackingRequest(
        ref_type=TrackingRefType.CONTAINER, ref_value="C1", carrier_scac="MAEU", client_ref="s"
    )
    with pytest.raises(TrackingRejectedError):
        await dcsa(lambda r: httpx.Response(400), carriers={"MAEU": push_carrier()}).subscribe(req)
    calls: list[httpx.Request] = []
    polling_only = DcsaCarrierSettings(base_url="https://x.test/v2", api_key=SecretStr("k"))
    ack = await dcsa(
        lambda r: calls.append(r) or httpx.Response(500), carriers={"MAEU": polling_only}
    ).subscribe(req)
    assert ack.status is SubscriptionStatus.ACTIVE
    assert calls == []


async def test_unsubscribe_deletes_our_subscription_by_its_callback_and_reference() -> None:
    seen: list[tuple[str, str]] = []
    mine = {
        "subscriptionID": "sub-mine",
        "callbackUrl": "https://app.test/webhooks/tracking/dcsa",
        "equipmentReference": "C1",
    }
    others = [
        {**mine, "subscriptionID": "sub-other-ref", "equipmentReference": "C2"},
        {**mine, "subscriptionID": "sub-other-url", "callbackUrl": "https://elsewhere.test/"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json=[*others, mine])
        return httpx.Response(204)

    await dcsa(handler, carriers={"MAEU": push_carrier()}).unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="C1", carrier_scac="MAEU")
    )
    assert seen == [
        ("GET", "/dcsa/tnt/v2/event-subscriptions"),
        ("DELETE", "/dcsa/tnt/v2/event-subscriptions/sub-mine"),
    ]


async def test_a_next_page_url_on_another_host_is_not_followed() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json=[], headers={"Next-Page": "https://evil.test/events?c=1"})

    with pytest.raises(TrackingError):
        await dcsa(handler).fetch(
            SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="C1")
        )
    assert hosts == ["carrier.test"]


async def test_a_cursor_after_a_url_page_keeps_the_reference_filter() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(
                200, json=[], headers={"Next-Page": "https://carrier.test/dcsa/tnt/v2/events?p=2"}
            )
        if len(seen) == 2:
            return httpx.Response(200, json=[], headers={"Next-Page": "cur3"})
        return httpx.Response(200, json=[])

    await dcsa(handler).fetch(SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="C1"))
    assert seen[2].url.params["cursor"] == "cur3"
    assert seen[2].url.params["equipmentReference"] == "C1"


async def test_unsubscribe_follows_cursor_and_url_pages() -> None:
    mine = {
        "subscriptionID": "sub-mine",
        "callbackUrl": "https://app.test/webhooks/tracking/dcsa",
        "equipmentReference": "C1",
    }
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        if request.method == "DELETE":
            return httpx.Response(204)
        if len(seen) == 1:
            return httpx.Response(200, json=[], headers={"Next-Page": "cur2"})
        if len(seen) == 2:
            assert request.url.params["cursor"] == "cur2"
            return httpx.Response(
                200,
                json=[],
                headers={"Next-Page": "https://carrier.test/dcsa/tnt/v2/event-subscriptions?p=3"},
            )
        return httpx.Response(200, json=[mine])

    await dcsa(handler, carriers={"MAEU": push_carrier()}).unsubscribe(
        SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="C1", carrier_scac="MAEU")
    )
    assert seen[2][1] == "https://carrier.test/dcsa/tnt/v2/event-subscriptions?p=3"
    assert seen[-1][0] == "DELETE"
