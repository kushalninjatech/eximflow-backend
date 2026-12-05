"""ShipsGo container tracking adapter (ADR 0415, on top of ADR 0004 and 0055).

Verified on 2026-12-06 against the official ShipsGo API v2 reference, https://api.shipsgo.com/docs/v2/
(its OpenAPI document, https://api.shipsgo.com/docs/v2/specs/openapi.json):

- REST base `https://api.shipsgo.com/v2`, header `X-Shipsgo-User-Token: <token>`, JSON bodies.
- `POST /ocean/shipments` registers a shipment: `container_number` (`^[A-Z]{4}[0-9]{7}$`) or
  `booking_number` (`^[a-zA-Z0-9/-]+$`), optional `carrier` (SCAC, `^(SG_)?[A-Z0-9]{4}$`),
  `reference` (5-128 characters, our own id), `followers`, `tags`. 200 -> `shipment.id`; 409
  `ALREADY_EXISTS` carries the existing `shipment`; 402 `NOT_ENOUGH_CREDITS`; 422 bad payload.
  Each create costs credits (`X-Shipsgo-Credits-Cost`).
- `GET /ocean/shipments/{id}` -> `shipment` with `status` (NEW, INPROGRESS, BOOKED, LOADED,
  SAILING, ARRIVED, DISCHARGED, UNTRACKED), `route` (port of loading/discharge with
  `date_of_discharge_predicted`), `containers[].movements[]` (`event` EMSH, GTIN, LOAD, DEPA, ARRV,
  DISC, GTOT, EMRT; `status` EST or ACT; `location.code` UN/LOCODE; `vessel`; `voyage`;
  `timestamp` with offset). Movements carry no id of their own.
- `DELETE /ocean/shipments/{id}` stops tracking. 429 when 100 requests/minute (per company) are
  exceeded; `X-RateLimit-*` headers.
- Webhooks (`OCEAN.SHIPMENTS.SHIPMENT_CREATED|UPDATED|DELETED`): POST with the shipment as JSON;
  header `X-Shipsgo-Webhook-Signature` = hex HMAC-SHA256 of the raw body keyed with the webhook's
  Secret Key (the docs give a test vector, used in the tests). `event.id` is the delivery id.
  Retried up to 3 times on 5xx. Signing is documented as optional on ShipsGo's side: here an
  unsigned or unconfigured webhook is always refused.

The API reports no free time (last free day) and no vessel positions: those stay empty.
Unverified details are marked `TODO(verify)`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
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
    DcsaEventType,
    EmptyIndicator,
    EquipmentEventCode,
    EventClassifier,
    LocationRole,
    SubscriptionStatus,
    TrackingProviderName,
    TrackingRefType,
    TransportEventCode,
)

BASE_URL = "https://api.shipsgo.com/v2"
SIGNATURE_HEADER = "x-shipsgo-webhook-signature"
TOKEN_HEADER = "X-Shipsgo-User-Token"  # noqa: S105 (a header name)
# Code of an event ShipsGo reports that we have no mapping for (kept, see `UNKNOWN_EVENT`).
UNKNOWN_CODE = "UNKN"

T = DcsaEventType.TRANSPORT
E = DcsaEventType.EQUIPMENT
ACT, EST = EventClassifier.ACT, EventClassifier.EST
LADEN, EMPTY = EmptyIndicator.LADEN, EmptyIndicator.EMPTY
_TE, _EE = TransportEventCode, EquipmentEventCode


@dataclass(frozen=True)
class MovementMapping:
    event_type: DcsaEventType
    code: str
    empty: EmptyIndicator | None = None
    # Where the event happens when its port is neither the port of loading nor of discharge.
    elsewhere: LocationRole = LocationRole.TRANSSHIPMENT


# ShipsGo `movements[].event` -> DCSA Track & Trace event (the OpenAPI enum, 2026-12-06).
MOVEMENT_MAP: dict[str, MovementMapping] = {
    # Empty container released to the shipper: the empty gate-out at origin.
    "EMSH": MovementMapping(E, _EE.GTOT, EMPTY, LocationRole.ORIGIN),
    "GTIN": MovementMapping(E, _EE.GTIN, LADEN, LocationRole.ORIGIN),
    "LOAD": MovementMapping(E, _EE.LOAD, LADEN),
    "DEPA": MovementMapping(T, _TE.DEPA),
    "ARRV": MovementMapping(T, _TE.ARRI),
    "DISC": MovementMapping(E, _EE.DISC, LADEN),
    "GTOT": MovementMapping(E, _EE.GTOT, LADEN, LocationRole.DESTINATION),
    # Empty container returned to the carrier: the empty gate-in at destination.
    "EMRT": MovementMapping(E, _EE.GTIN, EMPTY, LocationRole.DESTINATION),
}
# What we make of an event name we don't know: kept as a raw event (nothing is dropped) under a
# code no milestone rule reads.
UNKNOWN_EVENT = MovementMapping(DcsaEventType.SHIPMENT, UNKNOWN_CODE)

# ShipsGo shipment `status` -> subscription status.
STATUS_MAP: dict[str, SubscriptionStatus] = {
    "NEW": SubscriptionStatus.AWAITING,
    "INPROGRESS": SubscriptionStatus.AWAITING,
    "BOOKED": SubscriptionStatus.ACTIVE,
    "LOADED": SubscriptionStatus.ACTIVE,
    "SAILING": SubscriptionStatus.ACTIVE,
    "ARRIVED": SubscriptionStatus.ACTIVE,
    "DISCHARGED": SubscriptionStatus.ACTIVE,
    "UNTRACKED": SubscriptionStatus.FAILED,
}
# Statuses we know nothing about stay active: ShipsGo may add some, the events still flow.
DEFAULT_STATUS = SubscriptionStatus.ACTIVE

WEBHOOK_EVENTS: dict[str, SubscriptionStatus | None] = {
    "OCEAN.SHIPMENTS.SHIPMENT_CREATED": None,
    "OCEAN.SHIPMENTS.SHIPMENT_UPDATED": None,
    # Deleted at ShipsGo (by us or on the dashboard): tracking is over.
    "OCEAN.SHIPMENTS.SHIPMENT_DELETED": SubscriptionStatus.STOPPED,
}

_CARRIER = re.compile(r"^(SG_)?[A-Z0-9]{4}$")
_BOOKING = re.compile(r"^[a-zA-Z0-9/-]+$")

type Resource = dict[str, Any]


# ---------------------------------------------------------------- pure helpers


def _obj(value: object) -> Resource:
    return cast(Resource, value) if isinstance(value, dict) else {}


def _str(value: object) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _dt(value: object) -> datetime | None:
    text = _str(value)
    if text is None:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _locode(value: object) -> str | None:
    text = _str(value)
    return text.upper() if text and len(text) == 5 else None


def _route_port(route: Resource, key: str) -> str | None:
    return _locode(_obj(_obj(_obj(route.get(key)).get("location"))).get("code"))


def _role(mapping: MovementMapping, locode: str | None, route: Resource) -> LocationRole:
    pol, pod = _route_port(route, "port_of_loading"), _route_port(route, "port_of_discharge")
    if locode is not None and locode == pol:
        return LocationRole.ORIGIN
    if locode is not None and locode == pod:
        return LocationRole.DESTINATION
    if mapping.elsewhere is LocationRole.TRANSSHIPMENT and not (pol or pod):
        # Without a route there is no telling a transshipment from the end ports.
        return LocationRole.UNKNOWN
    return mapping.elsewhere


def event_from_movement(
    shipment_id: str, container: str | None, movement: Resource, route: Resource
) -> ProviderEvent | None:
    """One `containers[].movements[]` item -> a DCSA event; None when it has no usable time."""
    name = _str(movement.get("event"))
    at = _dt(movement.get("timestamp"))
    if name is None or at is None:
        return None
    mapping = MOVEMENT_MAP.get(name.upper(), UNKNOWN_EVENT)
    classifier = EST if _str(movement.get("status")) == "EST" else ACT
    location = _obj(movement.get("location"))
    locode = _locode(location.get("code"))
    vessel = _obj(movement.get("vessel"))
    imo, voyage = _str(vessel.get("imo")), _str(movement.get("voyage"))
    # ShipsGo gives movements no id. The key is what the movement is (not when): an actual event
    # keeps its id if its time is corrected; an estimate gets a new one for each new time (as
    # Terminal49's estimates do), so the schedule's history is kept.
    parts = [shipment_id, container or "", name, locode or "", imo or "", voyage or "", classifier]
    if classifier is EST:
        parts.append(at.isoformat())
    raw: dict[str, JsonValue] = {
        "shipment_id": shipment_id,
        "container": container,
        "movement": cast(dict[str, JsonValue], movement),
    }
    return ProviderEvent(
        provider_event_id=":".join(parts),
        event_type=mapping.event_type,
        event_code=mapping.code,
        classifier=classifier,
        event_at=at,
        location_unlocode=locode,
        location_name=_str(location.get("name")),
        location_role=_role(mapping, locode, route),
        vessel_name=_str(vessel.get("name")),
        vessel_imo=imo,
        voyage_no=voyage,
        container_number=container,
        empty_indicator=mapping.empty,
        source_event=name,
        raw=raw,
    )


def eta_event(shipment_id: str, route: Resource) -> ProviderEvent | None:
    """The carrier's predicted discharge-port arrival (`date_of_discharge_predicted`)."""
    port = _obj(route.get("port_of_discharge"))
    at = _dt(port.get("date_of_discharge_predicted"))
    if at is None:
        return None
    location = _obj(_obj(port.get("location")))
    return ProviderEvent(
        provider_event_id=f"shipment:{shipment_id}:eta:{at.isoformat()}",
        event_type=T,
        event_code=_TE.ARRI,
        classifier=EST,
        event_at=at,
        location_unlocode=_locode(location.get("code")),
        location_name=_str(location.get("name")),
        location_role=LocationRole.DESTINATION,
        source_event="route.date_of_discharge_predicted",
        raw={"shipment_id": shipment_id, "date_of_discharge_predicted": at.isoformat()},
    )


def status_of(shipment: Resource) -> SubscriptionStatus:
    return STATUS_MAP.get(str(shipment.get("status")), DEFAULT_STATUS)


def snapshot_from_shipment(shipment: Resource, *, container: str | None = None) -> TrackingSnapshot:
    """A `shipment` object (API answer or webhook) -> snapshot; `container` limits the movements."""
    sid = _str(shipment.get("id"))
    if sid is None:
        raise ValueError("shipment has no id")
    route = _obj(shipment.get("route"))
    status = status_of(shipment)
    events: list[ProviderEvent] = []
    eta = eta_event(sid, route)
    if eta is not None:
        events.append(eta)
    for item in shipment.get("containers") or []:
        number = _str(_obj(item).get("number"))
        if container is not None and (number or "").upper() != container.upper():
            continue
        for movement in _obj(item).get("movements") or []:
            event = event_from_movement(sid, number, _obj(movement), route)
            if event is not None:
                events.append(event)
    failure = (
        "shipsgo cannot track this number (UNTRACKED)"
        if status is SubscriptionStatus.FAILED
        else None
    )
    return TrackingSnapshot(
        status=status, external_ref=sid, failure_reason=failure, events=tuple(events)
    )


def parse_notification(body: bytes) -> WebhookUpdate:
    """Parse a ShipsGo webhook delivery: `{"event": {...}, "shipment": {...}}`."""
    try:
        doc = _obj(json.loads(body))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("webhook body is not JSON") from exc
    event = _obj(doc.get("event"))
    notification_id, name = _str(event.get("id")), _str(event.get("name"))
    shipment = _obj(doc.get("shipment"))
    sid = _str(shipment.get("id"))
    if notification_id is None or name is None or sid is None:
        raise ValueError("webhook body has no event id, event name or shipment id")
    if name not in WEBHOOK_EVENTS:
        # Air shipments or an event we don't know: not ours to ingest.
        raise ValueError(f"webhook event {name!r} is not an ocean shipment event")
    fixed = WEBHOOK_EVENTS[name]
    if fixed is not None:
        snapshot = TrackingSnapshot(status=fixed, external_ref=sid)
    else:
        snapshot = snapshot_from_shipment(shipment)
    return WebhookUpdate(
        notification_id=notification_id,
        event_name=name,
        keys=(sid,),
        snapshot=snapshot,
        # A bare shipment (no route, no containers yet) says nothing: ask again soon.
        needs_fetch=fixed is None
        and not snapshot.events
        and status_of(shipment)
        not in (
            SubscriptionStatus.AWAITING,
            SubscriptionStatus.FAILED,
        ),
    )


def signature_for(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str | None, body: bytes, headers: Mapping[str, str]) -> None:
    if not secret:
        raise WebhookRejectedError("no webhook secret configured")
    lowered = {k.lower(): v for k, v in headers.items()}
    sent = (lowered.get(SIGNATURE_HEADER) or "").strip().lower()
    if not sent:
        raise WebhookRejectedError("missing signature header")
    if not hmac.compare_digest(sent.encode(), signature_for(secret, body).encode()):
        raise WebhookRejectedError("signature mismatch")


# ---------------------------------------------------------------- HTTP adapter


class ShipsGoProvider:
    def __init__(
        self,
        api_key: str,
        *,
        webhook_secret: str | None = None,
        base_url: str = BASE_URL,
        timeout_s: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._secret = webhook_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_s
        self._transport = transport

    @property
    def name(self) -> str:
        return TrackingProviderName.SHIPSGO.value

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
            transport=self._transport,
            headers={
                TOKEN_HEADER: self._api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    @staticmethod
    def _check(response: httpx.Response) -> Resource:
        code = response.status_code
        if code in (400, 404, 422):
            message = _str(_obj(_safe_json(response)).get("message")) or ""
            raise TrackingRejectedError(f"shipsgo rejected the request ({code}: {message})")
        if code == 402:
            raise TrackingError("shipsgo account has not enough credits")
        if code >= 400:
            raise TrackingError(f"shipsgo answered {code}")
        return _obj(_safe_json(response))

    async def subscribe(self, request: TrackingRequest) -> SubscriptionAck:
        body: dict[str, Any] = {}
        # ShipsGo requires 5-128 characters; our subscription ids are UUIDs (36), so a shorter
        # ref only occurs in tests and is dropped rather than refused.
        if len(request.client_ref) >= 5:
            body["reference"] = request.client_ref[:128]
        if request.carrier_scac and _CARRIER.match(request.carrier_scac.upper()):
            body["carrier"] = request.carrier_scac.upper()
        # TODO(verify): the docs mark `carrier` nullable but don't say ShipsGo detects it when
        # omitted; a booking number without a carrier may be refused (422).
        if request.ref_type is TrackingRefType.CONTAINER:
            body["container_number"] = request.ref_value.upper()
        elif _BOOKING.match(request.ref_value):
            # TODO(verify): ShipsGo has no bill-of-lading field; a BL number is sent as the
            # booking number, which some carriers accept as the same reference.
            body["booking_number"] = request.ref_value
        else:
            raise TrackingRejectedError("shipsgo cannot track this reference format")
        try:
            async with self._client() as client:
                response = await client.post("/ocean/shipments", json=body)
        except httpx.HTTPError as exc:
            raise TrackingError(f"shipsgo unreachable: {type(exc).__name__}") from exc
        # 409 ALREADY_EXISTS carries the shipment: a retry after a crash between ShipsGo's 200 and
        # our commit lands on the same shipment (and costs no credit).
        doc = _obj(_safe_json(response)) if response.status_code == 409 else self._check(response)
        sid = _str(_obj(doc.get("shipment")).get("id"))
        if sid is None:
            # Retryable on purpose: a 409 or 200 without a shipment is an odd answer, not a
            # verdict on the reference, so the next attempt may succeed.
            raise TrackingError("shipsgo returned no shipment id")
        # A new shipment is INPROGRESS until ShipsGo has found it at the carrier.
        return SubscriptionAck(external_id=sid, status=SubscriptionStatus.AWAITING)

    async def fetch(self, ref: SubscriptionRef) -> TrackingSnapshot:
        sid = ref.external_ref or ref.external_id
        if sid is None:
            raise TrackingRejectedError("subscription was never registered")
        try:
            async with self._client() as client:
                response = await client.get(f"/ocean/shipments/{sid}")
        except httpx.HTTPError as exc:
            raise TrackingError(f"shipsgo unreachable: {type(exc).__name__}") from exc
        shipment = _obj(self._check(response).get("shipment"))
        if _str(shipment.get("id")) is None:
            raise TrackingError("shipsgo returned no shipment")
        container = ref.ref_value if ref.ref_type is TrackingRefType.CONTAINER else None
        return snapshot_from_shipment(shipment, container=container)

    async def unsubscribe(self, ref: SubscriptionRef) -> None:
        sid = ref.external_ref or ref.external_id
        if sid is None:
            return
        try:
            async with self._client() as client:
                response = await client.delete(f"/ocean/shipments/{sid}")
        except httpx.HTTPError as exc:
            raise TrackingError(f"shipsgo unreachable: {type(exc).__name__}") from exc
        if response.status_code == 404:
            return
        self._check(response)

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> None:
        verify_signature(self._secret, body, headers)

    def parse_webhook(self, body: bytes) -> WebhookUpdate:
        return parse_notification(body)


def _safe_json(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return {}
