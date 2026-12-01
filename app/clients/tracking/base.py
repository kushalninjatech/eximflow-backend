"""Container tracking port (ADR 0004, ADR 0055).

Providers (an aggregator such as Terminal49, a carrier's DCSA Track & Trace API, the fake) are
reached only through `TrackingProvider`. Every adapter normalises what it receives into
`ProviderEvent`s carrying DCSA Track & Trace codes, so nothing above this layer knows a vendor's
vocabulary. Calls that reach the provider (`subscribe`, `fetch`, `unsubscribe`) run only in workers,
never in request handlers (CLAUDE.md rule 4). Webhook verification and parsing are pure.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.core.tracking_constants import (
    DcsaEventType,
    EmptyIndicator,
    EventClassifier,
    LocationRole,
    SubscriptionStatus,
    TrackingRefType,
)


class TrackingError(Exception):
    """A provider call failed. Messages are safe to log (no keys, no payloads)."""

    retryable: bool = True


class TrackingRejectedError(TrackingError):
    """The provider refused the request for good (unknown carrier, invalid number)."""

    retryable = False


class WebhookRejectedError(ValueError):
    """The webhook is not genuine (bad or missing signature). The endpoint answers 401."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TrackingRequest(_Frozen):
    ref_type: TrackingRefType
    ref_value: str
    # Standard Carrier Alpha Code of the ocean carrier, when known.
    carrier_scac: str | None = None
    # Our subscription id, sent along so a duplicate request can be traced back to us.
    client_ref: str


class SubscriptionAck(_Frozen):
    external_id: str
    status: SubscriptionStatus
    failure_reason: str | None = None


class SubscriptionRef(_Frozen):
    ref_type: TrackingRefType
    ref_value: str
    carrier_scac: str | None = None
    external_id: str | None = None
    # The provider's own shipment id, once it knows it (Terminal49: the tracked shipment).
    external_ref: str | None = None


class ProviderEvent(_Frozen):
    """One tracking event, normalised to the DCSA Track & Trace model."""

    # Stable id of the event at the provider; the idempotency key for storing it.
    provider_event_id: str
    event_type: DcsaEventType
    # DCSA transport (ARRI/DEPA), equipment (LOAD/DISC/GTIN/GTOT/...) or shipment code.
    event_code: str
    classifier: EventClassifier
    event_at: datetime
    location_unlocode: str | None = None
    location_name: str | None = None
    location_role: LocationRole = LocationRole.UNKNOWN
    vessel_name: str | None = None
    vessel_imo: str | None = None
    voyage_no: str | None = None
    container_number: str | None = None
    empty_indicator: EmptyIndicator | None = None
    # The provider's own name for the event (kept for display and debugging).
    source_event: str | None = None
    raw: dict[str, JsonValue] = Field(default_factory=dict)


class VesselPosition(_Frozen):
    vessel_name: str | None = None
    vessel_imo: str | None = None
    latitude: Decimal
    longitude: Decimal
    speed_knots: Decimal | None = None
    heading_degrees: int | None = None
    position_at: datetime


class ContainerFreeTime(_Frozen):
    """Last free days the provider reports for a container at destination."""

    container_number: str
    pickup_last_free_day: date | None = None


class TrackingSnapshot(_Frozen):
    """What a fetch (or a webhook) tells us about one subscription."""

    status: SubscriptionStatus
    external_ref: str | None = None
    failure_reason: str | None = None
    events: tuple[ProviderEvent, ...] = ()
    positions: tuple[VesselPosition, ...] = ()
    free_time: tuple[ContainerFreeTime, ...] = ()


class WebhookUpdate(_Frozen):
    """One webhook delivery, parsed. `keys` identify the subscription(s) it is about."""

    notification_id: str
    event_name: str
    # External ids or refs of the subscription (tracking request id, provider shipment id).
    keys: tuple[str, ...]
    snapshot: TrackingSnapshot
    # The delivery is a hint only (minimal payload): poll the provider soon for the details.
    needs_fetch: bool = False


class TrackingProvider(Protocol):
    @property
    def name(self) -> str: ...

    async def subscribe(self, request: TrackingRequest) -> SubscriptionAck: ...

    async def fetch(self, ref: SubscriptionRef) -> TrackingSnapshot: ...

    async def unsubscribe(self, ref: SubscriptionRef) -> None: ...

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> None:
        """Raise `WebhookRejectedError` unless the delivery is signed by the provider."""
        ...

    def parse_webhook(self, body: bytes) -> WebhookUpdate:
        """Pure: turn a verified delivery into normalised data. Raises `ValueError` if unusable."""
        ...
