"""DCSA Track & Trace adapter skeleton, for carriers that publish the standard API (ADR 0055).

Events already arrive in the DCSA model, so mapping is mostly renaming. The event shape follows the
DCSA Track & Trace 2.2 interface standard (`eventID`, `eventType`, `eventClassifierCode`,
`eventDateTime`, `transportEventTypeCode` / `equipmentEventTypeCode` / `shipmentEventTypeCode`,
`equipmentReference`, `emptyIndicatorCode`, `transportCall.UNLocationCode`,
`transportCall.vessel.vesselName` / `vesselIMONumber`, `transportCall.exportVoyageNumber`).

Not verified against a live carrier (each carrier hosts its own base URL and auth), hence:
- TODO(verify): the polling query parameter names on `GET /events`
  (`carrierBookingReference`, `transportDocumentReference`, `equipmentReference`) and paging;
- TODO(verify): `POST /event-subscriptions` (callback URL + secret) and the
  `Notification-Signature: sha256=<hex>` header computed over the raw body. Until verified the
  adapter subscribes "polling only".
DCSA events don't say whether a port is origin, transshipment or destination; the tracking service
works that out from the shipment's ports.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast

import httpx
from pydantic import JsonValue

from app.clients.tracking.base import (
    ProviderEvent,
    SubscriptionAck,
    SubscriptionRef,
    TrackingError,
    TrackingRejectedError,
    TrackingRequest,
    TrackingSnapshot,
    WebhookRejectedError,
    WebhookUpdate,
)
from app.core.tracking_constants import (
    ALL_EVENT_CODES,
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    SubscriptionStatus,
    TrackingProviderName,
    TrackingRefType,
)

SIGNATURE_HEADER = "notification-signature"

QUERY_PARAMS: dict[TrackingRefType, str] = {
    TrackingRefType.BOOKING: "carrierBookingReference",
    TrackingRefType.BILL_OF_LADING: "transportDocumentReference",
    TrackingRefType.CONTAINER: "equipmentReference",
}

_CODE_KEYS = {
    DcsaEventType.TRANSPORT: "transportEventTypeCode",
    DcsaEventType.EQUIPMENT: "equipmentEventTypeCode",
    DcsaEventType.SHIPMENT: "shipmentEventTypeCode",
}


def _obj(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _str(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def event_from_dcsa(item: Mapping[str, Any]) -> ProviderEvent | None:
    """One DCSA Track & Trace event -> our normalised event, or None if it isn't usable."""
    try:
        event_type = DcsaEventType(str(item.get("eventType", "")).lower())
        classifier = EventClassifier(str(item.get("eventClassifierCode", "")).upper())
    except ValueError:
        return None
    code = _str(item.get(_CODE_KEYS[event_type]))
    event_id = _str(item.get("eventID"))
    raw_at = _str(item.get("eventDateTime"))
    if code is None or event_id is None or raw_at is None or code.upper() not in ALL_EVENT_CODES:
        return None
    try:
        at = datetime.fromisoformat(raw_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        return None
    call = _obj(item.get("transportCall"))
    vessel = _obj(call.get("vessel"))
    locode = _str(call.get("UNLocationCode")) or _str(
        _obj(item.get("eventLocation")).get("UNLocationCode")
    )
    empty = _str(item.get("emptyIndicatorCode"))
    return ProviderEvent(
        # An estimate keeps its id across revisions at some carriers; key it by time too.
        provider_event_id=event_id
        if classifier is EventClassifier.ACT
        else f"{event_id}:{at.isoformat()}",
        event_type=event_type,
        event_code=code.upper(),
        classifier=classifier,
        event_at=at,
        location_unlocode=locode.upper() if locode and len(locode) == 5 else None,
        location_name=_str(_obj(item.get("eventLocation")).get("locationName")),
        vessel_name=_str(vessel.get("vesselName")),
        vessel_imo=_str(vessel.get("vesselIMONumber")),
        voyage_no=_str(call.get("exportVoyageNumber")) or _str(call.get("importVoyageNumber")),
        container_number=_str(item.get("equipmentReference")),
        empty_indicator=EmptyIndicator(empty) if empty in ("LADEN", "EMPTY") else None,
        source_event=f"{event_type.value}.{code.upper()}",
        raw=cast(dict[str, JsonValue], dict(item)),
    )


def events_from(items: object) -> tuple[ProviderEvent, ...]:
    if not isinstance(items, list):
        return ()
    return tuple(e for e in (event_from_dcsa(_obj(i)) for i in items) if e is not None)


class DcsaTrackTraceProvider:
    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None,
        webhook_secret: str | None,
        timeout_s: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._secret = webhook_secret
        self._timeout = timeout_s
        self._transport = transport

    @property
    def name(self) -> str:
        return TrackingProviderName.DCSA.value

    async def subscribe(self, request: TrackingRequest) -> SubscriptionAck:
        # Polling only until event subscriptions are verified (see module docstring).
        return SubscriptionAck(
            external_id=f"{request.ref_type.value}:{request.ref_value}",
            status=SubscriptionStatus.ACTIVE,
        )

    async def fetch(self, ref: SubscriptionRef) -> TrackingSnapshot:
        headers = {"Accept": "application/json"}
        if self._api_key:
            # TODO(verify): carriers differ (API key header, OAuth2 client credentials).
            headers["API-Key"] = self._api_key
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                transport=self._transport,
                headers=headers,
            ) as client:
                response = await client.get(
                    "/events", params={QUERY_PARAMS[ref.ref_type]: ref.ref_value}
                )
        except httpx.HTTPError as exc:
            raise TrackingError(f"dcsa endpoint unreachable: {type(exc).__name__}") from exc
        if response.status_code in (400, 404):
            raise TrackingRejectedError(
                f"dcsa endpoint rejected the query ({response.status_code})"
            )
        if response.status_code >= 400:
            raise TrackingError(f"dcsa endpoint answered {response.status_code}")
        try:
            items = response.json()
        except ValueError as exc:
            raise TrackingError("dcsa endpoint returned no JSON") from exc
        return TrackingSnapshot(status=SubscriptionStatus.ACTIVE, events=events_from(items))

    async def unsubscribe(self, ref: SubscriptionRef) -> None:
        return None

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> None:
        if not self._secret:
            raise WebhookRejectedError("no webhook secret configured")
        lowered = {k.lower(): v for k, v in headers.items()}
        sent = (lowered.get(SIGNATURE_HEADER) or "").strip()
        if not sent.startswith("sha256="):
            raise WebhookRejectedError("missing signature header")
        expected = hmac.new(self._secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(
            sent.removeprefix("sha256=").lower().encode(), expected.encode()
        ):
            raise WebhookRejectedError("signature mismatch")

    def parse_webhook(self, body: bytes) -> WebhookUpdate:
        try:
            doc = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("webhook body is not JSON") from exc
        items = doc if isinstance(doc, list) else [doc]
        events = events_from(items)
        if not events:
            raise ValueError("webhook carried no usable DCSA event")
        keys = {
            v
            for i in items
            for v in (
                _str(_obj(i).get("carrierBookingReference")),
                _str(_obj(i).get("transportDocumentReference")),
                _str(_obj(i).get("equipmentReference")),
            )
            if v
        }
        # External ids are "<ref_type>:<value>" (see `subscribe`).
        ext = {f"{t.value}:{v}" for t in TrackingRefType for v in keys}
        return WebhookUpdate(
            notification_id=",".join(sorted(e.provider_event_id for e in events))[:255],
            event_name="dcsa.events",
            keys=tuple(sorted(ext)),
            snapshot=TrackingSnapshot(status=SubscriptionStatus.ACTIVE, events=events),
        )
