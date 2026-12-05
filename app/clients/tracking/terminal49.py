"""Terminal49 container tracking adapter (ADR 0055).

Verified on 2026-12-01 against https://terminal49.com/docs (API reference, webhook guide, event
catalog, payload examples):

- REST base `https://api.terminal49.com/v2`, header `Authorization: Token <key>`, JSON:API bodies.
- `POST /tracking_requests` with `data.type = "tracking_request"` and attributes `request_type`
  (`bill_of_lading` | `booking_number` | `container`), `request_number`, `scac` (or
  `auto_detect_vocc_scac: true`), `ref_numbers`. 201 → `data.id`, `data.attributes.status`
  (`pending`, `awaiting_manifest`, `created`, `failed`, `tracking_stopped`, `cancelled`). 422 has an
  `errors` array; 429 means 100 requests/minute were exceeded (`Retry-After`).
- `GET /tracking_requests/{id}` → `data.relationships.tracked_object.data.id` is the shipment.
- `GET /shipments/{id}?include=containers`; `PATCH /shipments/{id}/stop_tracking`.
- `GET /containers/{id}/transport_events` → `transport_event` items (`event`, `timestamp`,
  `voyage_number`, `location_locode`, `timezone`, `data_source`) with `vessel`/`location`
  relationships; follow `links.next` when present.
- Webhooks: header `X-T49-Webhook-Signature` = hex HMAC-SHA256 of the raw body keyed with the
  webhook's secret. `data.id` is the notification id (idempotency key); retried up to 12 times.

Re-verified on 2026-12-06 (ticket #320) against the published OpenAPI document
https://terminal49.com/docs/openapi.json ("Terminal49 API Reference", version 0.2.0) and the guides
under https://terminal49.com/docs/api-docs/ (in-depth-guides/webhooks, in-depth-guides/
tracking-request-lifecycle, webhooks/best-practices, useful-info/webhook-events-examples). The
documented example payloads are the fixtures in `tests/clients/tracking/fixtures/`.
What the docs leave open stays marked and is listed in `docs/reference/verify_register.yaml`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

import httpx
from pydantic import JsonValue

from app.clients.tracking.base import (
    ContainerFreeTime,
    ProviderEvent,
    SubscriptionAck,
    SubscriptionRef,
    TrackingError,
    TrackingRejectedError,
    TrackingRequest,
    TrackingSnapshot,
    VesselPosition,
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

BASE_URL = "https://api.terminal49.com/v2"
SIGNATURE_HEADER = "x-t49-webhook-signature"

T = DcsaEventType.TRANSPORT
E = DcsaEventType.EQUIPMENT
ACT, EST = EventClassifier.ACT, EventClassifier.EST
ORIG, X, D, IN = (
    LocationRole.ORIGIN,
    LocationRole.TRANSSHIPMENT,
    LocationRole.DESTINATION,
    LocationRole.INLAND,
)
LADEN, EMPTY = EmptyIndicator.LADEN, EmptyIndicator.EMPTY


@dataclass(frozen=True)
class EventMapping:
    event_type: DcsaEventType
    code: str
    classifier: EventClassifier
    role: LocationRole
    empty: EmptyIndicator | None = None


_TE, _EE = TransportEventCode, EquipmentEventCode

# Terminal49 event name -> DCSA Track & Trace event (the event catalog, 2026-12-01).
EVENT_MAP: dict[str, EventMapping] = {
    # origin
    "container.transport.empty_out": EventMapping(E, _EE.GTOT, ACT, ORIG, EMPTY),
    "container.transport.full_in": EventMapping(E, _EE.GTIN, ACT, ORIG, LADEN),
    "container.transport.vessel_loaded": EventMapping(E, _EE.LOAD, ACT, ORIG, LADEN),
    "container.transport.vessel_departed": EventMapping(T, _TE.DEPA, ACT, ORIG),
    # transshipment (and feeder legs, which are transshipments on a smaller vessel)
    "container.transport.transshipment_arrived": EventMapping(T, _TE.ARRI, ACT, X),
    "container.transport.transshipment_discharged": EventMapping(E, _EE.DISC, ACT, X, LADEN),
    "container.transport.transshipment_loaded": EventMapping(E, _EE.LOAD, ACT, X, LADEN),
    "container.transport.transshipment_departed": EventMapping(T, _TE.DEPA, ACT, X),
    "container.transport.feeder_arrived": EventMapping(T, _TE.ARRI, ACT, X),
    "container.transport.feeder_discharged": EventMapping(E, _EE.DISC, ACT, X, LADEN),
    "container.transport.feeder_loaded": EventMapping(E, _EE.LOAD, ACT, X, LADEN),
    "container.transport.feeder_departed": EventMapping(T, _TE.DEPA, ACT, X),
    # destination
    "container.transport.vessel_arrived": EventMapping(T, _TE.ARRI, ACT, D),
    "container.transport.vessel_discharged": EventMapping(E, _EE.DISC, ACT, D, LADEN),
    "container.transport.full_out": EventMapping(E, _EE.GTOT, ACT, D, LADEN),
    "container.transport.delivered": EventMapping(E, _EE.DROP, ACT, D, LADEN),
    "container.transport.empty_in": EventMapping(E, _EE.GTIN, ACT, D, EMPTY),
    # inland rail
    "container.transport.rail_loaded": EventMapping(E, _EE.LOAD, ACT, IN, LADEN),
    "container.transport.rail_departed": EventMapping(T, _TE.DEPA, ACT, IN),
    "container.transport.rail_arrived": EventMapping(T, _TE.ARRI, ACT, IN),
    "container.transport.rail_unloaded": EventMapping(E, _EE.DISC, ACT, IN, LADEN),
    "container.transport.arrived_at_inland_destination": EventMapping(T, _TE.ARRI, ACT, IN),
    # estimates
    "container.transport.estimated.vessel_departed": EventMapping(T, _TE.DEPA, EST, ORIG),
    "container.transport.estimated.vessel_arrived": EventMapping(T, _TE.ARRI, EST, D),
    "shipment.estimated.arrival": EventMapping(T, _TE.ARRI, EST, D),
    "container.transport.estimated.arrived_at_inland_destination": EventMapping(
        T, _TE.ARRI, EST, IN
    ),
}
# Berthing is a step of the arrival we already record as ARRI; availability changes carry no event
# of their own but mean the container's terminal data (last free day) changed: fetch it.
IGNORED_EVENTS = frozenset({"container.transport.vessel_berthed"})
FETCH_HINT_EVENTS = frozenset(
    {
        "container.transport.available",
        "container.transport.not_available",
        "container.updated",
        "container.created",
        "container.pickup_lfd.changed",
        "container.pickup_lfd_line.changed",
        "container.pickup_lfd_terminal.changed",
        "container.detention_lfd_line.changed",
        "container.pod_terminal_changed",
    }
)

REQUEST_TYPES: dict[TrackingRefType, str] = {
    TrackingRefType.CONTAINER: "container",
    TrackingRefType.BOOKING: "booking_number",
    TrackingRefType.BILL_OF_LADING: "bill_of_lading",
}

STATUS_MAP: dict[str, SubscriptionStatus] = {
    "pending": SubscriptionStatus.AWAITING,
    "awaiting_manifest": SubscriptionStatus.AWAITING,
    "created": SubscriptionStatus.ACTIVE,
    "failed": SubscriptionStatus.FAILED,
    "tracking_stopped": SubscriptionStatus.STOPPED,
    "cancelled": SubscriptionStatus.STOPPED,
}

TRACKING_REQUEST_EVENTS: dict[str, SubscriptionStatus] = {
    "tracking_request.succeeded": SubscriptionStatus.ACTIVE,
    "tracking_request.failed": SubscriptionStatus.FAILED,
    "tracking_request.awaiting_manifest": SubscriptionStatus.AWAITING,
    "tracking_request.tracking_stopped": SubscriptionStatus.STOPPED,
}


# ---------------------------------------------------------------- pure helpers


type Resource = dict[str, Any]


def _obj(value: object) -> Resource:
    return cast(Resource, value) if isinstance(value, dict) else {}


def _str(value: object) -> str | None:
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


def _date(value: object) -> date | None:
    text = _str(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        # Vessel coordinates arrive as JSON numbers; go through str so no binary float leaks in.
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _rel_id(resource: Resource, name: str) -> tuple[str, str] | None:
    data = _obj(_obj(_obj(resource.get("relationships")).get(name)).get("data"))
    rid, rtype = _str(data.get("id")), _str(data.get("type"))
    return (rtype, rid) if rid and rtype else None


def _locode(value: object) -> str | None:
    text = _str(value)
    return text.upper() if text and len(text) == 5 else None


class Included:
    """`included` resources indexed by (type, id)."""

    def __init__(self, items: object) -> None:
        self._by_key: dict[tuple[str, str], Resource] = {}
        if isinstance(items, list):
            for item in items:
                r = _obj(item)
                rtype, rid = _str(r.get("type")), _str(r.get("id"))
                if rtype and rid:
                    self._by_key[(rtype, rid)] = r

    def get(self, key: tuple[str, str] | None) -> Resource:
        return self._by_key.get(key, {}) if key else {}

    def of_type(self, rtype: str) -> list[Resource]:
        return [r for (t, _), r in self._by_key.items() if t == rtype]

    def add(self, resource: Resource) -> None:
        rtype, rid = _str(resource.get("type")), _str(resource.get("id"))
        if rtype and rid:
            self._by_key[(rtype, rid)] = resource


def event_from_resource(
    resource: Resource, included: Included, *, fallback_locode: str | None = None
) -> ProviderEvent | None:
    """A `transport_event` or `estimated_event` resource -> a DCSA event, or None if unmapped."""
    attrs = _obj(resource.get("attributes"))
    name = _str(attrs.get("event"))
    if name is None or name in IGNORED_EVENTS or name not in EVENT_MAP:
        return None
    mapping = EVENT_MAP[name]
    # Legacy estimated payloads use `estimated_timestamp`.
    at = _dt(attrs.get("timestamp")) or _dt(attrs.get("estimated_timestamp"))
    rid = _str(resource.get("id"))
    if at is None or rid is None:
        return None
    # A transport event Terminal49 withdrew (a carrier or terminal correction) is listed by
    # GET /containers/{id}/transport_events with `invalidated_at` set (OpenAPI 0.2.0, accessed
    # 2026-12-06); its replacement points back through `previous_version`. Never record a withdrawn one.
    if attrs.get("invalidated_at"):
        return None
    vessel = _obj(included.get(_rel_id(resource, "vessel")).get("attributes"))
    location = _obj(included.get(_rel_id(resource, "location")).get("attributes"))
    container = _obj(included.get(_rel_id(resource, "container")).get("attributes"))
    # An estimate keeps its id while its time changes; each new time is a new event for us.
    # TODO(verify): whether Terminal49 issues a new estimated_event id per change. The webhook guide
    # (accessed 2026-12-06) says only that each ETA change sends a notification referencing an
    # `estimated_event`; keying by time is safe whichever way it behaves (see verify_register.yaml).
    event_id = f"{rid}:{at.isoformat()}" if mapping.classifier is EST else rid
    raw: dict[str, JsonValue] = {
        "id": rid,
        "type": _str(resource.get("type")),
        "attributes": cast(dict[str, JsonValue], attrs),
    }
    return ProviderEvent(
        provider_event_id=event_id,
        event_type=mapping.event_type,
        event_code=mapping.code,
        classifier=mapping.classifier,
        event_at=at,
        location_unlocode=_locode(attrs.get("location_locode"))
        or _locode(location.get("code"))
        or fallback_locode,
        location_name=_str(location.get("name")),
        location_role=mapping.role,
        vessel_name=_str(vessel.get("name")),
        vessel_imo=_str(vessel.get("imo")),
        voyage_no=_str(attrs.get("voyage_number")),
        container_number=_str(container.get("number")),
        empty_indicator=mapping.empty,
        source_event=name,
        raw=raw,
    )


def positions_from(included: Included) -> tuple[VesselPosition, ...]:
    out: list[VesselPosition] = []
    for vessel in included.of_type("vessel"):
        attrs = _obj(vessel.get("attributes"))
        lat, lon = _decimal(attrs.get("latitude")), _decimal(attrs.get("longitude"))
        at = _dt(attrs.get("position_timestamp"))
        if lat is None or lon is None or at is None:
            continue
        if not (Decimal(-90) <= lat <= Decimal(90) and Decimal(-180) <= lon <= Decimal(180)):
            continue
        heading = attrs.get("navigational_heading_degrees")
        out.append(
            VesselPosition(
                vessel_name=_str(attrs.get("name")),
                vessel_imo=_str(attrs.get("imo")),
                latitude=lat,
                longitude=lon,
                speed_knots=_decimal(attrs.get("nautical_speed_knots")),
                heading_degrees=int(heading)
                if isinstance(heading, int | float) and not isinstance(heading, bool)
                else None,
                position_at=at,
            )
        )
    return tuple(out)


def free_time_from(included: Included) -> tuple[ContainerFreeTime, ...]:
    out: list[ContainerFreeTime] = []
    for container in included.of_type("container"):
        attrs = _obj(container.get("attributes"))
        number = _str(attrs.get("number"))
        lfd = _date(attrs.get("pickup_lfd"))
        if number and lfd:
            out.append(ContainerFreeTime(container_number=number, pickup_last_free_day=lfd))
    return tuple(out)


def shipment_estimates(shipment: Resource) -> list[ProviderEvent]:
    """ETD/ETA estimates carried on the shipment resource itself (`pol_etd_at`, `pod_eta_at`)."""
    attrs = _obj(shipment.get("attributes"))
    sid = _str(shipment.get("id")) or "unknown"
    out: list[ProviderEvent] = []
    pairs = (
        ("pol_etd_at", TransportEventCode.DEPA, ORIG, "port_of_lading_locode"),
        ("pod_eta_at", TransportEventCode.ARRI, D, "port_of_discharge_locode"),
    )
    for key, code, role, locode_key in pairs:
        at = _dt(attrs.get(key))
        if at is None:
            continue
        out.append(
            ProviderEvent(
                provider_event_id=f"shipment:{sid}:{key}:{at.isoformat()}",
                event_type=T,
                event_code=code,
                classifier=EST,
                event_at=at,
                location_unlocode=_locode(attrs.get(locode_key)),
                location_role=role,
                vessel_name=_str(attrs.get("pod_vessel_name")) if role is D else None,
                vessel_imo=_str(attrs.get("pod_vessel_imo")) if role is D else None,
                voyage_no=_str(attrs.get("pod_voyage_number")) if role is D else None,
                source_event=f"shipment.{key}",
                raw={"shipment_id": sid, key: at.isoformat()},
            )
        )
    return out


def parse_notification(body: bytes) -> WebhookUpdate:
    """Parse a Terminal49 webhook notification (JSON:API document)."""
    try:
        doc = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("webhook body is not JSON") from exc
    data = _obj(_obj(doc).get("data"))
    notification_id = _str(data.get("id"))
    attrs = _obj(data.get("attributes"))
    name = _str(attrs.get("event"))
    if notification_id is None or name is None:
        raise ValueError("webhook body has no notification id or event")
    included = Included(_obj(doc).get("included"))
    reference = included.get(_rel_id(data, "reference_object"))

    keys: list[str] = [str(_str(s.get("id"))) for s in included.of_type("shipment") if s.get("id")]
    status = SubscriptionStatus.ACTIVE
    failure: str | None = None
    external_ref = keys[0] if keys else None
    events: list[ProviderEvent] = []

    if name.startswith("tracking_request."):
        request = reference or (included.of_type("tracking_request") or [{}])[0]
        rid = _str(request.get("id"))
        if rid:
            keys.append(rid)
        status = TRACKING_REQUEST_EVENTS.get(name, SubscriptionStatus.AWAITING)
        failure = _str(_obj(request.get("attributes")).get("failed_reason"))
        tracked = _rel_id(request, "tracked_object")
        if tracked is not None:
            external_ref = tracked[1]
            keys.append(tracked[1])
    elif reference:
        pod = None
        for s in included.of_type("shipment"):
            pod = _locode(_obj(s.get("attributes")).get("port_of_discharge_locode"))
        event = event_from_resource(reference, included, fallback_locode=pod)
        if event is not None:
            events.append(event)

    return WebhookUpdate(
        notification_id=notification_id,
        event_name=name,
        keys=tuple(dict.fromkeys(k for k in keys if k)),
        snapshot=TrackingSnapshot(
            status=status,
            external_ref=external_ref,
            failure_reason=failure,
            events=tuple(events),
            positions=positions_from(included),
            free_time=free_time_from(included),
        ),
        needs_fetch=name in FETCH_HINT_EVENTS or (not events and name.startswith("container.")),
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


class Terminal49Provider:
    def __init__(
        self,
        api_key: str,
        *,
        webhook_secret: str | None,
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
        return TrackingProviderName.TERMINAL49.value

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
            transport=self._transport,
            headers={
                "Authorization": f"Token {self._api_key}",
                # The OpenAPI document (0.2.0, accessed 2026-12-06) declares `application/json` as
                # the only request and response media type of every operation we call.
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    @staticmethod
    def _check(response: httpx.Response) -> Resource:
        if response.status_code in (400, 404, 422):
            codes = [
                str(_obj(e).get("code") or _obj(e).get("title") or "")
                for e in _obj(_safe_json(response)).get("errors") or []
            ]
            raise TrackingRejectedError(
                f"terminal49 rejected the request ({response.status_code}: {', '.join(codes)})"
            )
        if response.status_code >= 400:
            raise TrackingError(f"terminal49 answered {response.status_code}")
        return _obj(_safe_json(response))

    async def subscribe(self, request: TrackingRequest) -> SubscriptionAck:
        attributes: dict[str, Any] = {
            "request_type": REQUEST_TYPES[request.ref_type],
            "request_number": request.ref_value,
            "ref_numbers": [request.client_ref],
        }
        if request.carrier_scac:
            attributes["scac"] = request.carrier_scac
        else:
            attributes["auto_detect_vocc_scac"] = True
        # The create call documents only 201 and 422 (+429). A request for a shipment that already
        # exists ends `failed` with `failed_reason: "duplicate"` ("Tracking request lifecycle",
        # accessed 2026-12-06), so a crash-retry shows up as a failed subscription, not as an HTTP
        # error; `STATUS_MAP` carries it through as failed.
        try:
            async with self._client() as client:
                response = await client.post(
                    "/tracking_requests",
                    json={"data": {"type": "tracking_request", "attributes": attributes}},
                )
        except httpx.HTTPError as exc:
            raise TrackingError(f"terminal49 unreachable: {type(exc).__name__}") from exc
        data = _obj(self._check(response).get("data"))
        rid = _str(data.get("id"))
        if rid is None:
            raise TrackingError("terminal49 returned no tracking request id")
        attrs = _obj(data.get("attributes"))
        return SubscriptionAck(
            external_id=rid,
            status=STATUS_MAP.get(str(attrs.get("status")), SubscriptionStatus.AWAITING),
            failure_reason=_str(attrs.get("failed_reason")),
        )

    async def fetch(self, ref: SubscriptionRef) -> TrackingSnapshot:
        try:
            async with self._client() as client:
                return await self._fetch(client, ref)
        except httpx.HTTPError as exc:
            raise TrackingError(f"terminal49 unreachable: {type(exc).__name__}") from exc

    async def _fetch(self, client: httpx.AsyncClient, ref: SubscriptionRef) -> TrackingSnapshot:
        shipment_id = ref.external_ref
        status = SubscriptionStatus.ACTIVE
        failure: str | None = None
        if shipment_id is None:
            if ref.external_id is None:
                raise TrackingRejectedError("subscription was never registered")
            doc = self._check(
                await client.get(
                    f"/tracking_requests/{ref.external_id}", params={"include": "tracked_object"}
                )
            )
            data = _obj(doc.get("data"))
            attrs = _obj(data.get("attributes"))
            status = STATUS_MAP.get(str(attrs.get("status")), SubscriptionStatus.AWAITING)
            failure = _str(attrs.get("failed_reason"))
            tracked = _rel_id(data, "tracked_object")
            shipment_id = tracked[1] if tracked else None
            if shipment_id is None:
                return TrackingSnapshot(status=status, failure_reason=failure)

        doc = self._check(
            await client.get(f"/shipments/{shipment_id}", params={"include": "containers"})
        )
        shipment = _obj(doc.get("data"))
        included = Included(doc.get("included"))
        included.add(shipment)
        events: list[ProviderEvent] = shipment_estimates(shipment)
        pod = _locode(_obj(shipment.get("attributes")).get("port_of_discharge_locode"))
        wanted = ref.ref_value.upper() if ref.ref_type is TrackingRefType.CONTAINER else None
        for container in included.of_type("container"):
            number = _str(_obj(container.get("attributes")).get("number"))
            if wanted is not None and (number or "").upper() != wanted:
                continue
            cid = _str(container.get("id"))
            if cid is None:
                continue
            # `include` is a comma-delimited list of the transport_event relationships (OpenAPI
            # 0.2.0, GET /containers/{id}/transport_events, accessed 2026-12-06): shipment,
            # container, vessel, location, terminal, previous_version.
            url: str | None = f"/containers/{cid}/transport_events"
            params: dict[str, str] | None = {"include": "vessel,location"}
            while url:
                page = self._check(await client.get(url, params=params))
                page_included = Included(page.get("included"))
                page_included.add(container)
                for item in page.get("data") or []:
                    event = event_from_resource(_obj(item), page_included, fallback_locode=pod)
                    if event is not None:
                        if event.container_number is None:
                            event = event.model_copy(update={"container_number": number})
                        events.append(event)
                for vessel in page_included.of_type("vessel"):
                    included.add(vessel)
                url, params = _str(_obj(page.get("links")).get("next")), None
        return TrackingSnapshot(
            status=status,
            external_ref=shipment_id,
            failure_reason=failure,
            events=tuple(events),
            positions=positions_from(included),
            free_time=free_time_from(included),
        )

    async def unsubscribe(self, ref: SubscriptionRef) -> None:
        try:
            async with self._client() as client:
                if ref.external_ref is not None:
                    response = await client.patch(f"/shipments/{ref.external_ref}/stop_tracking")
                    if response.status_code != 404:
                        self._check(response)
                elif ref.external_id is not None:
                    await self._cancel_request(client, ref.external_id)
        except httpx.HTTPError as exc:
            raise TrackingError(f"terminal49 unreachable: {type(exc).__name__}") from exc

    async def _cancel_request(self, client: httpx.AsyncClient, request_id: str) -> None:
        """`PATCH /tracking_requests/{id}/cancel` (OpenAPI 0.2.0, accessed 2026-12-06).

        Only a `pending` or `awaiting_manifest` request can be cancelled; any other status (and a
        request of another account) answers 422, and an unknown id answers 500, not 404. A 422 can
        mean the shipment now exists, so then the shipment is looked up and stopped instead.
        """
        response = await client.patch(f"/tracking_requests/{request_id}/cancel")
        if response.status_code == 404:
            return
        if response.status_code != 422:
            self._check(response)
            return
        doc = self._check(
            await client.get(
                f"/tracking_requests/{request_id}", params={"include": "tracked_object"}
            )
        )
        tracked = _rel_id(_obj(doc.get("data")), "tracked_object")
        if tracked is not None:
            stop = await client.patch(f"/shipments/{tracked[1]}/stop_tracking")
            if stop.status_code != 404:
                self._check(stop)

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> None:
        verify_signature(self._secret, body, headers)

    def parse_webhook(self, body: bytes) -> WebhookUpdate:
        return parse_notification(body)


def _safe_json(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return {}
