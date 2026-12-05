"""DCSA Track & Trace adapter, for carriers that publish the standard API (ADR 0055).

Events already arrive in the DCSA model, so mapping is mostly renaming. The event shape follows the
DCSA Track & Trace 2.2.0 interface standard (`eventID`, `eventType`, `eventClassifierCode`,
`eventDateTime`, `transportEventTypeCode` / `equipmentEventTypeCode` / `shipmentEventTypeCode`,
`equipmentReference`, `emptyIndicatorCode`, `transportCall.UNLocationCode`,
`transportCall.vessel.vesselName` / `vesselIMONumber`, `transportCall.exportVoyageNumber`).

Verified on 2026-12-06 (ticket #320) against the DCSA Track & Trace OpenAPI 2.2.0 published on
SwaggerHub (https://api.swaggerhub.com/apis/dcsaorg/DCSA_TNT/2.2.0 with its domains
EVENT_DOMAIN 1.0.4 and DCSA_DOMAIN 1.0.3; the DCSA Standards Public Reference,
https://reference.dcsa.org/content/standards/releases/track-and-trace, now lists v3, whose spec is
not publicly readable, see the register entry):
- polling is `GET /v2/events` with the query parameters `carrierBookingReference`,
  `transportDocumentReference`, `equipmentReference`, `limit` and `cursor`; a page's successor is
  announced in the `Next-Page` response header;
- push is `POST /v2/event-subscriptions` (body: `callbackUrl`, a required Base64 `secret`, and the
  same reference names as filters; 201 with a `subscriptionID`), `GET` to list them and
  `DELETE /v2/event-subscriptions/{subscriptionID}` (204);
- the carrier posts a JSON array of events to the callback with `Notification-Signature:
  sha256=<hex>`, an HMAC-SHA256 over the raw body bytes;
- the standard has no security scheme: each carrier decides, so authentication is a per-carrier
  setting (`DcsaCarrierSettings`: API key in a named header, or OAuth2 client credentials).
`base_url` is the carrier's root including the version path (`https://carrier/dcsa/tnt/v2`).
TODO(verify): which key the carrier signs with (the decoded `secret` bytes or the Base64 text; both
are accepted here) and which authentication each real carrier uses; both need a carrier's portal.
DCSA events don't say whether a port is origin, transshipment or destination; the tracking service
works that out from the shipment's ports.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
from pydantic import JsonValue, SecretStr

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
from app.core import clock
from app.core.config import DcsaCarrierSettings
from app.core.tracking_constants import (
    ALL_EVENT_CODES,
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    SubscriptionStatus,
    TrackingProviderName,
    TrackingRefType,
)

log = logging.getLogger(__name__)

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
    # The spec types `vesselIMONumber` as a string but its own example is a number, so carriers
    # may send either.
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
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


PAGE_LIMIT = 100
MAX_PAGES = 50
# An access token is renewed this long before the carrier says it expires.
TOKEN_SKEW = timedelta(seconds=30)
DEFAULT_TOKEN_TTL = timedelta(minutes=5)


class DcsaTrackTraceProvider:
    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None,
        webhook_secret: str | None,
        timeout_s: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
        carriers: Mapping[str, DcsaCarrierSettings] | None = None,
    ) -> None:
        # The single endpoint (DCSA_TNT_BASE_URL) is the fallback for a carrier with no entry.
        self._default = DcsaCarrierSettings(
            base_url=base_url.rstrip("/"),
            auth="api_key" if api_key else "none",
            api_key=SecretStr(api_key) if api_key else None,
            webhook_secret=SecretStr(webhook_secret) if webhook_secret else None,
        )
        self._carriers = {k.upper(): v for k, v in (carriers or {}).items()}
        self._timeout = timeout_s
        self._transport = transport
        self._tokens: dict[str, tuple[str, datetime]] = {}

    @property
    def name(self) -> str:
        return TrackingProviderName.DCSA.value

    def _carrier(self, scac: str | None) -> tuple[str, DcsaCarrierSettings]:
        key = (scac or "").upper()
        if key in self._carriers:
            return key, self._carriers[key]
        if not scac and len(self._carriers) == 1 and not self._default.base_url:
            return next(iter(self._carriers.items()))
        if not self._default.base_url:
            raise TrackingRejectedError(f"no DCSA endpoint configured for carrier {key or '?'}")
        return "", self._default

    async def _token(
        self, key: str, cfg: DcsaCarrierSettings, client: httpx.AsyncClient, *, renew: bool
    ) -> str:
        cached = self._tokens.get(key)
        if cached and not renew and cached[1] > clock.now():
            return cached[0]
        if not (cfg.token_url and cfg.client_id and cfg.client_secret):
            raise TrackingRejectedError("dcsa carrier has no OAuth2 client credentials")
        form = {"grant_type": "client_credentials"}
        if cfg.scope:
            form["scope"] = cfg.scope
        secret = cfg.client_secret.get_secret_value()
        auth = httpx.Auth()  # no client authentication header
        if cfg.token_client_auth == "basic":  # noqa: S105 - a mode name, not a secret
            auth = httpx.BasicAuth(cfg.client_id, secret)
        else:
            form |= {"client_id": cfg.client_id, "client_secret": secret}
        response = await client.post(cfg.token_url, data=form, auth=auth)
        if response.status_code in (400, 401, 403):
            raise TrackingRejectedError(
                f"dcsa token endpoint refused the credentials ({response.status_code})"
            )
        if response.status_code >= 400:
            raise TrackingError(f"dcsa token endpoint answered {response.status_code}")
        try:
            doc = _obj(response.json())
        except ValueError as exc:
            raise TrackingError("dcsa token endpoint returned no JSON") from exc
        token = _str(doc.get("access_token"))
        if token is None:
            raise TrackingError("dcsa token endpoint returned no access_token")
        expires_in = doc.get("expires_in")
        ttl = (
            timedelta(seconds=expires_in)
            if isinstance(expires_in, int | float) and expires_in > 0
            else DEFAULT_TOKEN_TTL
        )
        self._tokens[key] = (token, clock.now() + max(ttl - TOKEN_SKEW, timedelta(0)))
        return token

    async def _send(
        self,
        scac: str | None,
        method: str,
        url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        json_body: object = None,
    ) -> httpx.Response:
        key, cfg = self._carrier(scac)
        try:
            async with httpx.AsyncClient(
                base_url=cfg.base_url,
                timeout=self._timeout,
                transport=self._transport,
                headers={"Accept": "application/json"},
            ) as client:
                for attempt in (0, 1):
                    headers: dict[str, str] = {}
                    if cfg.auth == "api_key" and cfg.api_key:
                        headers[cfg.api_key_header] = cfg.api_key.get_secret_value()
                    elif cfg.auth == "oauth2_client_credentials":
                        token = await self._token(key, cfg, client, renew=attempt == 1)
                        headers["Authorization"] = f"Bearer {token}"
                    response = await client.request(
                        method, url, params=params, json=json_body, headers=headers
                    )
                    # A token the carrier no longer accepts is renewed once.
                    if response.status_code != 401 or cfg.auth != "oauth2_client_credentials":
                        break
        except httpx.HTTPError as exc:
            raise TrackingError(f"dcsa endpoint unreachable: {type(exc).__name__}") from exc
        return response

    @staticmethod
    def _check(response: httpx.Response) -> None:
        if response.status_code in (400, 404, 422):
            raise TrackingRejectedError(
                f"dcsa endpoint rejected the request ({response.status_code})"
            )
        if response.status_code >= 400:
            raise TrackingError(f"dcsa endpoint answered {response.status_code}")

    def _next_page(
        self,
        scac: str | None,
        response: httpx.Response,
        path: str,
        base: dict[str, str | int],
    ) -> tuple[str, dict[str, str | int] | None] | None:
        """The request for the page after `response`, or None on the last page.

        `Next-Page` is a cursor value (as in the spec's example) or, at some carriers, a URL. A URL
        is followed only on the carrier's own origin, because our credentials go with it.
        """
        more = (response.headers.get("Next-Page") or "").strip()
        if not more:
            return None
        if more.startswith(("http://", "https://")):
            _, cfg = self._carrier(scac)
            want, got = urlsplit(cfg.base_url), urlsplit(more)
            if (got.scheme, got.netloc) != (want.scheme, want.netloc):
                raise TrackingError("dcsa Next-Page points to another host; not followed")
            return more, None
        return path, {**base, "cursor": more}

    async def subscribe(self, request: TrackingRequest) -> SubscriptionAck:
        ack = SubscriptionAck(
            external_id=f"{request.ref_type.value}:{request.ref_value}",
            status=SubscriptionStatus.ACTIVE,
        )
        # Push only for a carrier configured with our callback URL and a shared secret; the
        # others are polled.
        _, cfg = self._carrier(request.carrier_scac)
        if cfg.callback_url is None or cfg.webhook_secret is None:
            return ack
        secret = base64.b64encode(cfg.webhook_secret.get_secret_value().encode("utf-8"))
        response = await self._send(
            request.carrier_scac,
            "POST",
            "/event-subscriptions",
            json_body={
                "callbackUrl": cfg.callback_url,
                "secret": secret.decode("ascii"),
                QUERY_PARAMS[request.ref_type]: request.ref_value,
            },
        )
        self._check(response)
        return ack

    async def fetch(self, ref: SubscriptionRef) -> TrackingSnapshot:
        base: dict[str, str | int] = {
            QUERY_PARAMS[ref.ref_type]: ref.ref_value,
            "limit": PAGE_LIMIT,
        }
        url = "/events"
        params: dict[str, str | int] | None = base
        items: list[object] = []
        for page_no in range(MAX_PAGES):
            response = await self._send(ref.carrier_scac, "GET", url, params=params)
            self._check(response)
            try:
                page = response.json()
            except ValueError as exc:
                raise TrackingError("dcsa endpoint returned no JSON") from exc
            if isinstance(page, list):
                items.extend(page)
            nxt = self._next_page(ref.carrier_scac, response, "/events", base)
            if nxt is None:
                break
            url, params = nxt
            if page_no == MAX_PAGES - 1:
                log.warning("dcsa events truncated at %d pages", MAX_PAGES)
        return TrackingSnapshot(status=SubscriptionStatus.ACTIVE, events=events_from(items))

    async def unsubscribe(self, ref: SubscriptionRef) -> None:
        _, cfg = self._carrier(ref.carrier_scac)
        if cfg.callback_url is None or cfg.webhook_secret is None:
            return
        # The subscription id isn't kept (our external id is the reference), so find ours by its
        # callback URL and reference filter, then delete it.
        param = QUERY_PARAMS[ref.ref_type]
        base: dict[str, str | int] = {"limit": PAGE_LIMIT}
        url = "/event-subscriptions"
        params: dict[str, str | int] | None = base
        for _ in range(MAX_PAGES):
            response = await self._send(ref.carrier_scac, "GET", url, params=params)
            self._check(response)
            try:
                page = response.json()
            except ValueError as exc:
                raise TrackingError("dcsa endpoint returned no JSON") from exc
            for item in page if isinstance(page, list) else []:
                sub = _obj(item)
                sid = _str(sub.get("subscriptionID"))
                if (
                    sid
                    and _str(sub.get("callbackUrl")) == cfg.callback_url
                    and _str(sub.get(param)) == ref.ref_value
                ):
                    gone = await self._send(
                        ref.carrier_scac, "DELETE", f"/event-subscriptions/{sid}"
                    )
                    if gone.status_code != 404:
                        self._check(gone)
            nxt = self._next_page(ref.carrier_scac, response, "/event-subscriptions", base)
            if nxt is None:
                break
            url, params = nxt

    def _secrets(self) -> list[str]:
        configs = [self._default, *self._carriers.values()]
        return [c.webhook_secret.get_secret_value() for c in configs if c.webhook_secret]

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> None:
        secrets = self._secrets()
        if not secrets:
            raise WebhookRejectedError("no webhook secret configured")
        lowered = {k.lower(): v for k, v in headers.items()}
        sent = (lowered.get(SIGNATURE_HEADER) or "").strip()
        if not sent.startswith("sha256="):
            raise WebhookRejectedError("missing signature header")
        given = sent.removeprefix("sha256=").lower().encode()
        # The callback doesn't name the carrier, so any configured secret may have signed it (so
        # carrier A's secret could vouch for events on carrier B's references; see the register). The
        # key is the secret's bytes, or its Base64 text (see the module docstring).
        for secret in secrets:
            raw = secret.encode("utf-8")
            for key in (raw, base64.b64encode(raw)):
                if hmac.compare_digest(
                    given, hmac.new(key, body, hashlib.sha256).hexdigest().encode()
                ):
                    return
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
        # A 2.2 event names its booking and transport document in `documentReferences`
        # (`BKG` / `TRD`); some carriers also send the references as top-level fields.
        keys = {
            v
            for i in items
            for v in (
                _str(_obj(i).get("carrierBookingReference")),
                _str(_obj(i).get("transportDocumentReference")),
                _str(_obj(i).get("equipmentReference")),
                *(
                    _str(_obj(d).get("documentReferenceValue"))
                    for d in (_obj(i).get("documentReferences") or [])
                ),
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
