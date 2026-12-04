"""Live tracking and exception-plan request/response schemas (ADR 0055-0057)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.approval_constants import ActionType
from app.core.tracking_constants import (
    BuyerImpact,
    DcsaEventType,
    EventClassifier,
    ExceptionKind,
    ExceptionStatus,
    FreeTimeKind,
    LocationRole,
    MessageRecipientRole,
    RecoveryOptionKey,
    SubscriptionStatus,
    TrackingProviderName,
    TrackingRefType,
)
from app.schemas.common import Decimal4, StrictModel
from app.schemas.pagination import Page
from app.validators.container import validate_container_number


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


Scac = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z]{2,4}$")]
RefValue = Annotated[
    str,
    BeforeValidator(_upper),
    StringConstraints(min_length=3, max_length=64, pattern=r"^[A-Z0-9][A-Z0-9\-/ ]*$"),
]


def _strip_spaces(value: str) -> str:
    return "".join(value.split())


class TrackingSubscribe(StrictModel):
    ref_type: TrackingRefType
    ref_value: Annotated[RefValue, AfterValidator(_strip_spaces)]
    carrier_scac: Scac | None = None
    # Link the subscription to a container on the shipment (container numbers are matched anyway).
    container_id: uuid.UUID | None = None
    # Default: the workspace's configured provider.
    provider: TrackingProviderName | None = None

    @model_validator(mode="after")
    def _container_number(self) -> TrackingSubscribe:
        if self.ref_type is TrackingRefType.CONTAINER:
            result = validate_container_number(self.ref_value)
            if not result.ok or result.value is None:
                raise ValueError(result.message or "Not a valid container number.")
            self.ref_value = result.value
        return self


class TrackingSubscriptionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    container_id: uuid.UUID | None
    provider: TrackingProviderName
    ref_type: TrackingRefType
    ref_value: str
    carrier_scac: str | None
    status: SubscriptionStatus
    status_label: str = ""
    failure_reason: str | None
    last_event_at: datetime | None
    last_polled_at: datetime | None
    last_webhook_at: datetime | None
    created_at: datetime


class TrackingEventRead(BaseModel):
    id: uuid.UUID
    event_type: DcsaEventType
    event_code: str
    label: str
    classifier: EventClassifier
    event_at: datetime
    location_unlocode: str | None
    location_name: str | None
    location_role: LocationRole
    vessel_name: str | None
    vessel_imo: str | None
    voyage_no: str | None
    container_number: str | None
    container_id: uuid.UUID | None
    provider: TrackingProviderName
    source_event: str | None
    received_at: datetime


class VesselPositionRead(BaseModel):
    vessel_name: str | None
    vessel_imo: str | None
    # Degrees, for the map (display only).
    latitude: float
    longitude: float
    speed_knots: float | None
    heading_degrees: int | None
    position_at: datetime


class FreeTimeRead(BaseModel):
    kind: FreeTimeKind
    container_number: str | None
    starts_at: datetime | None
    last_free_day: date
    expires_at: datetime
    stopped_at: datetime | None
    running: bool
    days_left: int
    # --- #259 origin detention: free days counted, days past them, per-diem estimate (ADR 0355).
    free_days: int | None = None
    days_over: int = 0
    per_diem: MoneyOut | None = Field(
        None, description="Estimate: per-diem rate of the selected quote, per day over."
    )
    cost_so_far: MoneyOut | None = Field(
        None, description="Estimate, not an invoice: days over x per-diem."
    )


class ShipmentTracking(BaseModel):
    shipment_id: uuid.UUID
    ref: str
    etd: datetime | None
    eta: datetime | None
    baseline_eta: datetime | None
    delay_hours: int
    subscriptions: list[TrackingSubscriptionRead]
    # Chronological by event time.
    events: list[TrackingEventRead]
    latest_position: VesselPositionRead | None
    positions: list[VesselPositionRead]
    free_time: list[FreeTimeRead]
    # The clock that ends first among those still running (what alerts follow).
    free_time_ends: FreeTimeRead | None
    open_exceptions: int
    # --- #259 sum of the clocks' costs so far (one currency; null when unknown or mixed).
    free_time_cost_total: MoneyOut | None = Field(
        None,
        description="Estimate of exposure: sum of cost_so_far over all clocks. Overlapping"
        " demurrage and combined clocks of one container are both counted.",
    )


# ---------------------------------------------------------------- exception plans


class ExceptionPlanRequest(StrictModel):
    kind: ExceptionKind
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class ExceptionChoose(StrictModel):
    option: RecoveryOptionKey


class MoneyOut(BaseModel):
    amount: Decimal4
    currency: str


class RecoveryMessageRead(BaseModel):
    recipient: MessageRecipientRole
    action_type: ActionType
    topic: str
    party_id: uuid.UUID | None
    subject: str
    body: str


class RecoveryTaskRead(BaseModel):
    title: str
    due_in_hours: int


class RecoveryOptionRead(BaseModel):
    key: RecoveryOptionKey
    title: str
    detail: str
    delay_days: int | None
    cost: MoneyOut | None
    # none: no extra cost; unknown: a fee nobody can know yet; difference: vs the current
    # booking's quote; landed: the alternative's full landed cost (no current quote to compare).
    cost_note: str
    buyer_impact: BuyerImpact
    buyer_impact_label: str
    new_eta: datetime | None
    messages: list[RecoveryMessageRead]
    tasks: list[RecoveryTaskRead]
    follow_up_hours: list[int]
    quote_id: uuid.UUID | None


class ShipmentExceptionRead(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    kind: ExceptionKind
    status: ExceptionStatus
    summary: str
    facts: dict[str, Any]
    options: list[RecoveryOptionRead]
    # "ai" when a model worded the messages, else "template".
    wording: str
    chosen_option: RecoveryOptionKey | None
    chosen_by: uuid.UUID | None
    chosen_at: datetime | None
    outcome: dict[str, Any]
    note: str | None
    created_at: datetime
    version: int


class ShipmentExceptionListRead(ShipmentExceptionRead):
    """An exception in the workspace-wide list: the per-shipment item plus its shipment's ref."""

    shipment_ref: str


class ShipmentExceptionPage(Page[ShipmentExceptionListRead]):
    pass


def money_out(amount: Decimal | None, currency: str | None) -> MoneyOut | None:
    if amount is None or currency is None:
        return None
    return MoneyOut(amount=amount, currency=currency)


class TrackingMapEvent(BaseModel):
    event_code: str
    label: str
    event_at: datetime
    location_unlocode: str | None
    vessel_name: str | None


class TrackingMapPosition(BaseModel):
    latitude: float
    longitude: float
    position_at: datetime
    vessel_name: str | None
