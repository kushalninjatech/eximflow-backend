"""DCSA Track & Trace skeleton, the fake provider, and the provider registry factory."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.clients.tracking.base import (
    SubscriptionRef,
    TrackingError,
    TrackingRejectedError,
    TrackingRequest,
    TrackingSnapshot,
    WebhookRejectedError,
    WebhookUpdate,
)
from app.clients.tracking.dcsa import DcsaTrackTraceProvider, event_from_dcsa, events_from
from app.clients.tracking.factory import build_tracking_providers
from app.clients.tracking.fake import FakeTrackingProvider, fake_signature
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    LocationRole,
    SubscriptionStatus,
    TrackingRefType,
)

DEPARTURE: dict[str, Any] = {
    "eventID": "evt-1",
    "eventType": "TRANSPORT",
    "eventClassifierCode": "ACT",
    "eventDateTime": "2031-03-10T18:00:00Z",
    "transportEventTypeCode": "DEPA",
    "transportCall": {
        "UNLocationCode": "INNSA",
        "exportVoyageNumber": "612W",
        "vessel": {"vesselName": "SYNTHETIC STAR", "vesselIMONumber": "9000001"},
    },
    "carrierBookingReference": "SYNBK1",
}
LOAD: dict[str, Any] = {
    "eventID": "evt-2",
    "eventType": "EQUIPMENT",
    "eventClassifierCode": "EST",
    "eventDateTime": "2031-03-10T10:00:00Z",
    "equipmentEventTypeCode": "LOAD",
    "equipmentReference": "CSQU3054383",
    "emptyIndicatorCode": "LADEN",
    "eventLocation": {"UNLocationCode": "INNSA", "locationName": "Nhava Sheva"},
}


def test_dcsa_transport_event() -> None:
    e = event_from_dcsa(DEPARTURE)
    assert e is not None
    assert (e.event_type, e.event_code, e.classifier) == (
        DcsaEventType.TRANSPORT,
        "DEPA",
        EventClassifier.ACT,
    )
    assert e.event_at == datetime(2031, 3, 10, 18, tzinfo=UTC)
    assert (e.location_unlocode, e.vessel_name, e.vessel_imo, e.voyage_no) == (
        "INNSA",
        "SYNTHETIC STAR",
        "9000001",
        "612W",
    )
    # DCSA doesn't say where on the route: the service resolves it from the shipment's ports.
    assert e.location_role is LocationRole.UNKNOWN
    assert e.provider_event_id == "evt-1"


def test_dcsa_equipment_estimate_is_keyed_by_time() -> None:
    e = event_from_dcsa(LOAD)
    assert e is not None
    assert e.event_type is DcsaEventType.EQUIPMENT
    assert e.container_number == "CSQU3054383"
    assert e.empty_indicator is EmptyIndicator.LADEN
    assert e.location_name == "Nhava Sheva"
    assert e.provider_event_id.startswith("evt-2:")


@pytest.mark.parametrize(
    "change",
    [
        {"eventType": "WEATHER"},
        {"eventClassifierCode": "XXX"},
        {"transportEventTypeCode": "ZZZZ"},
        {"transportEventTypeCode": None},
        {"eventID": None},
        {"eventDateTime": "yesterday"},
        {"eventDateTime": "2031-03-10T18:00:00"},
    ],
)
def test_unusable_dcsa_events_are_dropped(change: dict[str, Any]) -> None:
    assert event_from_dcsa({**DEPARTURE, **change}) is None


def test_events_from_ignores_non_lists() -> None:
    assert events_from({"eventID": "x"}) == ()
    assert len(events_from([DEPARTURE, LOAD, {"junk": 1}])) == 2


def dcsa(handler: Any = None, secret: str | None = "dcsa-secret") -> DcsaTrackTraceProvider:  # noqa: S107
    return DcsaTrackTraceProvider(
        "https://carrier.test/v2",
        api_key="k",
        webhook_secret=secret,
        transport=httpx.MockTransport(handler or (lambda r: httpx.Response(200, json=[]))),
    )


async def test_dcsa_polls_events_by_reference() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[DEPARTURE])

    snap = await dcsa(handler).fetch(
        SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="SYNBK1")
    )
    assert [e.event_code for e in snap.events] == ["DEPA"]
    assert seen[0].url.params["carrierBookingReference"] == "SYNBK1"
    assert seen[0].headers["API-Key"] == "k"


@pytest.mark.parametrize(("status", "error"), [(404, TrackingRejectedError), (500, TrackingError)])
async def test_dcsa_errors(status: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        await dcsa(lambda r: httpx.Response(status)).fetch(
            SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="CSQU3054383")
        )


async def test_dcsa_bad_json_and_network() -> None:
    with pytest.raises(TrackingError):
        await dcsa(lambda r: httpx.Response(200, content=b"nope")).fetch(
            SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="C")
        )

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(TrackingError):
        await dcsa(boom).fetch(SubscriptionRef(ref_type=TrackingRefType.CONTAINER, ref_value="C"))


async def test_dcsa_subscribe_is_polling_only_and_unsubscribe_is_a_no_op() -> None:
    p = dcsa()
    ack = await p.subscribe(
        TrackingRequest(ref_type=TrackingRefType.BOOKING, ref_value="SYNBK1", client_ref="s")
    )
    assert (ack.external_id, ack.status) == ("booking:SYNBK1", SubscriptionStatus.ACTIVE)
    await p.unsubscribe(SubscriptionRef(ref_type=TrackingRefType.BOOKING, ref_value="SYNBK1"))
    assert p.name == "dcsa"


def test_dcsa_webhook_signature_and_parse() -> None:
    body = json.dumps([DEPARTURE]).encode()
    sig = hmac.new(b"dcsa-secret", body, hashlib.sha256).hexdigest()
    p = dcsa()
    p.verify_webhook(body, {"Notification-Signature": f"sha256={sig}"})
    update = p.parse_webhook(body)
    assert "booking:SYNBK1" in update.keys
    assert update.snapshot.events[0].event_code == "DEPA"
    for headers in ({}, {"Notification-Signature": "sha256=00"}, {"Notification-Signature": sig}):
        with pytest.raises(WebhookRejectedError):
            p.verify_webhook(body, headers)
    with pytest.raises(WebhookRejectedError):
        dcsa(secret=None).verify_webhook(body, {"Notification-Signature": f"sha256={sig}"})
    with pytest.raises(ValueError, match="no usable"):
        p.parse_webhook(b"[]")
    with pytest.raises(ValueError, match="not JSON"):
        p.parse_webhook(b"{")


# ---------------------------------------------------------------- fake


async def test_fake_scripts_fetches_and_records_calls() -> None:
    fake = FakeTrackingProvider()
    snap = TrackingSnapshot(status=SubscriptionStatus.AWAITING)
    fake.script("SYNBL1", snap)
    ref = SubscriptionRef(ref_type=TrackingRefType.BILL_OF_LADING, ref_value="SYNBL1")
    assert await fake.fetch(ref) == snap
    ack = await fake.subscribe(
        TrackingRequest(ref_type=TrackingRefType.BILL_OF_LADING, ref_value="SYNBL1", client_ref="c")
    )
    assert ack.external_id == "fake-c"
    fake.failures["SYNBL1"] = TrackingRejectedError("nope")
    with pytest.raises(TrackingRejectedError):
        await fake.unsubscribe(ref)
    await fake.unsubscribe(ref)
    assert len(fake.unsubscribed) == 1


def test_fake_webhook_roundtrip() -> None:
    fake = FakeTrackingProvider()
    update = WebhookUpdate(
        notification_id="n1",
        event_name="fake",
        keys=("k",),
        snapshot=TrackingSnapshot(status=SubscriptionStatus.ACTIVE),
    )
    body = update.model_dump_json().encode()
    fake.verify_webhook(body, {"X-Fake-Signature": fake_signature(body)})
    assert fake.parse_webhook(body) == update
    with pytest.raises(WebhookRejectedError):
        fake.verify_webhook(body, {"X-Fake-Signature": "bad"})
    with pytest.raises(ValueError, match="fake"):
        fake.parse_webhook(b"{}")


# ---------------------------------------------------------------- factory


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def test_factory_in_test_falls_back_to_the_fake() -> None:
    reg = build_tracking_providers(_settings(app_env=AppEnv.TEST))
    assert reg.default_name == "fake"
    assert isinstance(reg.default, FakeTrackingProvider)
    assert reg.get("terminal49") is None


def test_factory_enables_configured_providers() -> None:
    reg = build_tracking_providers(
        _settings(
            app_env=AppEnv.TEST,
            terminal49_api_key=SecretStr("k"),
            terminal49_webhook_secret=SecretStr("s"),
            dcsa_tnt_base_url="https://carrier.test",
        )
    )
    assert reg.default_name == "terminal49"
    assert reg.get("dcsa") is not None
    assert reg.get("fake") is not None


def test_factory_in_production_has_no_fake_and_no_default_without_keys() -> None:
    reg = build_tracking_providers(_settings(app_env=AppEnv.PRODUCTION))
    assert reg.providers == {}
    assert reg.default is None
