"""Shipment request/response schemas: the shipment, its cargo lines, bookings, containers,
milestones and tasks, plus the list/board, Gantt, calendar and map views."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.constants import ActorType, ProductCategory, TradeDirection
from app.core.copy import MILESTONE_LABELS
from app.core.shipment_constants import (
    BookingStatus,
    CalendarItemKind,
    CutoffKind,
    IncotermCode,
    MilestoneCode,
    MilestoneSource,
    PackingMaterial,
    PaymentMethod,
    RiskLevel,
    ShipmentGroupBy,
    ShipmentStage,
    TaskAssigneeType,
    TaskSource,
    TaskStatus,
    TimelineItemKind,
    TransportMode,
    VgmMethod,
)
from app.schemas.common import (
    CountryCode,
    CurrencyCode,
    Decimal4,
    DecimalIn,
    Name,
    PositiveMoney,
    ShortText,
    StrictModel,
    UnitCode,
)
from app.schemas.tracking import TrackingMapEvent, TrackingMapPosition
from app.validators.container import validate_container_number, validate_container_type
from app.validators.incoterms import TransportMode as IncotermMode
from app.validators.incoterms import validate_incoterm
from app.validators.locode import validate_locode
from app.validators.result import Result


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


def _check[T](result: Result[T]) -> T:
    """Turn a deterministic validator's result into a pydantic error (422) or its value."""
    if not result.ok or result.value is None:
        raise ValueError(result.message or "Not valid.")
    return result.value


def _locode(value: str) -> str:
    return _check(validate_locode(value))


def _container_number(value: str) -> str:
    return _check(validate_container_number(value))


def _size_type(value: str) -> str:
    """ISO 6346 size/type, accepting unambiguous trade shorthand (40HC -> 45G1)."""
    return _check(validate_container_type(value)).code


# UN/LOCODE, ISO 6346 numbers and size/type codes are checked by `app.validators`.
Unlocode = Annotated[str, AfterValidator(_locode)]
HsCode = Annotated[
    str,
    BeforeValidator(lambda v: v.replace(".", "").strip() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[0-9]{4,12}$"),
]
PackageCode = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z0-9]{2}$")]
ContainerNumber = Annotated[str, AfterValidator(_container_number)]
SizeType = Annotated[str, AfterValidator(_size_type)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Measure = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
FreeDays = Annotated[int, Field(ge=0, le=365)]
Count = Annotated[int, Field(ge=0, le=1_000_000)]


def check_incoterm(incoterm: str, place: str | None, mode: str) -> str | None:
    """Incoterms 2020 rule against the transport mode (FOB/FAS/CFR/CIF are sea only).
    Returns the problem, or None. The named place is recommended but not required yet."""
    result = validate_incoterm(incoterm, place, mode=IncotermMode(mode), require_place=False)
    return None if result.ok else result.message


def _eta_after_etd(etd: datetime | None, eta: datetime | None) -> None:
    if etd is not None and eta is not None and eta < etd:
        raise ValueError("ETA can't be before ETD.")


# ---------------------------------------------------------------- shipment


class ShipmentCreate(StrictModel):
    trade_direction: TradeDirection = TradeDirection.EXPORT
    customer_id: uuid.UUID
    shipper_id: uuid.UUID | None = None
    consignee_id: uuid.UUID | None = None
    consignee_text: LongText | None = None
    notify_party_id: uuid.UUID | None = None
    notify_text: LongText | None = None
    mode: TransportMode = TransportMode.SEA
    origin_country: CountryCode | None = None
    destination_country: CountryCode
    place_of_receipt: ShortText | None = None
    pol: Unlocode | None = None
    pod: Unlocode | None = None
    place_of_delivery: ShortText | None = None
    incoterm: IncotermCode
    incoterm_place: ShortText | None = None
    payment_method: PaymentMethod
    payment_terms_days: Annotated[int, Field(ge=0, le=720)] | None = None
    sales_order_id: uuid.UUID | None = None
    lc_id: uuid.UUID | None = None
    packing_material: PackingMaterial | None = None
    is_fcl: bool = True
    owner_user_id: uuid.UUID | None = None
    etd: AwareDatetime | None = None
    eta: AwareDatetime | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None

    @model_validator(mode="after")
    def _dates(self) -> ShipmentCreate:
        _eta_after_etd(self.etd, self.eta)
        problem = check_incoterm(self.incoterm, self.incoterm_place, self.mode)
        if problem:
            raise ValueError(problem)
        return self


_REQUIRED_ON_UPDATE = ("customer_id", "destination_country", "incoterm", "payment_method", "mode")


class ShipmentUpdate(StrictModel):
    """Everything but the stage (use transitions), the reference and the trade direction."""

    customer_id: uuid.UUID | None = None
    shipper_id: uuid.UUID | None = None
    consignee_id: uuid.UUID | None = None
    consignee_text: LongText | None = None
    notify_party_id: uuid.UUID | None = None
    notify_text: LongText | None = None
    mode: TransportMode | None = None
    origin_country: CountryCode | None = None
    destination_country: CountryCode | None = None
    place_of_receipt: ShortText | None = None
    pol: Unlocode | None = None
    pod: Unlocode | None = None
    place_of_delivery: ShortText | None = None
    incoterm: IncotermCode | None = None
    incoterm_place: ShortText | None = None
    payment_method: PaymentMethod | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=720)] | None = None
    sales_order_id: uuid.UUID | None = None
    lc_id: uuid.UUID | None = None
    packing_material: PackingMaterial | None = None
    is_fcl: bool | None = None
    owner_user_id: uuid.UUID | None = None
    etd: AwareDatetime | None = None
    eta: AwareDatetime | None = None
    notes: Annotated[str, Field(max_length=5000)] | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> ShipmentUpdate:
        for name in (*_REQUIRED_ON_UPDATE, "is_fcl"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        _eta_after_etd(self.etd, self.eta)
        return self


class RiskReasonRead(BaseModel):
    code: str
    severity: RiskLevel
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class ShipmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ref: str
    trade_direction: TradeDirection
    customer_id: uuid.UUID
    shipper_id: uuid.UUID | None
    consignee_id: uuid.UUID | None
    consignee_text: str | None
    notify_party_id: uuid.UUID | None
    notify_text: str | None
    mode: TransportMode
    origin_country: str | None
    destination_country: str
    place_of_receipt: str | None
    pol: str | None
    pod: str | None
    place_of_delivery: str | None
    incoterm: IncotermCode
    incoterm_place: str | None
    payment_method: PaymentMethod
    payment_terms_days: int | None
    sales_order_id: uuid.UUID | None
    lc_id: uuid.UUID | None
    packing_material: PackingMaterial | None
    is_fcl: bool
    stage: ShipmentStage
    previous_stage: ShipmentStage | None
    stage_changed_at: datetime | None
    hold_reason: str | None
    cancel_reason: str | None
    owner_user_id: uuid.UUID | None
    etd: datetime | None
    eta: datetime | None
    value_amount: Decimal4 | None
    value_currency: str | None
    risk_level: RiskLevel
    risk_reasons: list[RiskReasonRead]
    risk_computed_at: datetime | None
    open_blocking_discrepancies: int
    payment_overdue: bool
    notes: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class TransitionRequest(StrictModel):
    to: ShipmentStage
    reason: Reason | None = None


# ---------------------------------------------------------------- cargo lines


def _weights_have_unit(
    net: Decimal | None, gross: Decimal | None, unit: str | None, *, partial: bool
) -> None:
    if (net is not None or gross is not None) and unit is None and not partial:
        raise ValueError("Give the weight unit (for example KGM) with the weights.")
    if net is not None and gross is not None and gross < net:
        raise ValueError("Gross weight can't be less than net weight.")


class ShipmentLineCreate(StrictModel):
    product_id: uuid.UUID | None = None
    sales_order_line_id: uuid.UUID | None = None
    description: LongText
    hs_code: HsCode | None = None
    quantity: Quantity
    quantity_unit: UnitCode
    packages_count: Count | None = None
    package_type: PackageCode | None = None
    net_weight: Measure | None = None
    gross_weight: Measure | None = None
    weight_unit: UnitCode | None = None
    volume: Measure | None = None
    volume_unit: UnitCode | None = None
    value_amount: PositiveMoney | None = None
    value_currency: CurrencyCode | None = None
    origin_country: CountryCode | None = None
    marks_and_numbers: LongText | None = None

    @model_validator(mode="after")
    def _units(self) -> ShipmentLineCreate:
        _weights_have_unit(self.net_weight, self.gross_weight, self.weight_unit, partial=False)
        if self.volume is not None and self.volume_unit is None:
            raise ValueError("Give the volume unit (for example MTQ) with the volume.")
        if (self.value_amount is None) != (self.value_currency is None):
            raise ValueError("Set the value and its currency together.")
        return self


class ShipmentLineUpdate(StrictModel):
    product_id: uuid.UUID | None = None
    sales_order_line_id: uuid.UUID | None = None
    description: LongText | None = None
    hs_code: HsCode | None = None
    quantity: Quantity | None = None
    quantity_unit: UnitCode | None = None
    packages_count: Count | None = None
    package_type: PackageCode | None = None
    net_weight: Measure | None = None
    gross_weight: Measure | None = None
    weight_unit: UnitCode | None = None
    volume: Measure | None = None
    volume_unit: UnitCode | None = None
    value_amount: PositiveMoney | None = None
    value_currency: CurrencyCode | None = None
    origin_country: CountryCode | None = None
    marks_and_numbers: LongText | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> ShipmentLineUpdate:
        for name in ("description", "quantity", "quantity_unit"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        _weights_have_unit(self.net_weight, self.gross_weight, self.weight_unit, partial=True)
        return self


class ShipmentLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    line_no: int
    product_id: uuid.UUID | None
    sales_order_line_id: uuid.UUID | None
    description: str
    hs_code: str | None
    quantity: Decimal4
    quantity_unit: str
    packages_count: int | None
    package_type: str | None
    net_weight: Decimal4 | None
    gross_weight: Decimal4 | None
    weight_unit: str | None
    volume: Decimal4 | None
    volume_unit: str | None
    value_amount: Decimal4 | None
    value_currency: str | None
    origin_country: str | None
    marks_and_numbers: str | None


# ---------------------------------------------------------------- bookings and cut-offs


class _BookingFields(StrictModel):
    carrier_id: uuid.UUID | None = None
    forwarder_id: uuid.UUID | None = None
    booking_request_ref: Reference | None = None
    booking_number: Reference | None = None
    service_contract_ref: Reference | None = None
    vessel_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = (
        None
    )
    vessel_imo: Annotated[str, StringConstraints(pattern=r"^[0-9]{7}$")] | None = None
    voyage_no: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] | None = None
    service_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] | None = (
        None
    )
    etd: AwareDatetime | None = None
    eta: AwareDatetime | None = None
    si_cutoff: AwareDatetime | None = None
    vgm_cutoff: AwareDatetime | None = None
    dg_cutoff: AwareDatetime | None = None
    cy_cutoff: AwareDatetime | None = None
    doc_cutoff: AwareDatetime | None = None
    empty_pickup_depot: ShortText | None = None
    free_days_origin: FreeDays | None = None
    free_days_destination: FreeDays | None = None


class BookingCreate(_BookingFields):
    """A new booking becomes the shipment's current one; earlier bookings are kept as history."""

    status: Literal[BookingStatus.REQUESTED, BookingStatus.RECEIVED, BookingStatus.CONFIRMED] = (
        BookingStatus.REQUESTED
    )

    @model_validator(mode="after")
    def _valid(self) -> BookingCreate:
        if self.carrier_id is None and self.forwarder_id is None:
            raise ValueError("Choose the carrier or the forwarder.")
        _eta_after_etd(self.etd, self.eta)
        return self


class BookingUpdate(_BookingFields):
    """Confirm with `POST .../confirm`; other status changes go here."""

    status: (
        Literal[
            BookingStatus.RECEIVED,
            BookingStatus.PENDING_AMENDMENT,
            BookingStatus.REJECTED,
            BookingStatus.CANCELLED,
            BookingStatus.COMPLETED,
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _valid(self) -> BookingUpdate:
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status can't be empty.")
        _eta_after_etd(self.etd, self.eta)
        return self


class BookingConfirm(_BookingFields):
    """The carrier's confirmation: its booking number, and usually vessel, dates and cut-offs."""

    booking_number: Reference

    @model_validator(mode="after")
    def _valid(self) -> BookingConfirm:
        _eta_after_etd(self.etd, self.eta)
        return self


class CutoffWrite(StrictModel):
    """Set or clear (null) one cut-off of a booking."""

    at: AwareDatetime | None


class CutoffRead(BaseModel):
    kind: CutoffKind
    label: str
    at: datetime
    done: bool


class BookingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    carrier_id: uuid.UUID | None
    forwarder_id: uuid.UUID | None
    booking_request_ref: str | None
    booking_number: str | None
    service_contract_ref: str | None
    status: BookingStatus
    vessel_name: str | None
    vessel_imo: str | None
    voyage_no: str | None
    service_code: str | None
    etd: datetime | None
    eta: datetime | None
    si_cutoff: datetime | None
    vgm_cutoff: datetime | None
    dg_cutoff: datetime | None
    cy_cutoff: datetime | None
    doc_cutoff: datetime | None
    empty_pickup_depot: str | None
    free_days_origin: int | None
    free_days_destination: int | None
    confirmed_at: datetime | None
    is_current: bool
    created_at: datetime


# ---------------------------------------------------------------- containers


class ContainerCreate(StrictModel):
    booking_id: uuid.UUID | None = None
    container_number: ContainerNumber | None = None
    size_type: SizeType | None = None
    seal_numbers: Annotated[
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]],
        Field(max_length=10),
    ] = Field(default_factory=list)
    tare_weight: Measure | None = None
    cargo_weight: Measure | None = None
    vgm_weight: Measure | None = None
    weight_unit: UnitCode | None = None
    vgm_method: VgmMethod | None = None
    vgm_submitted_at: AwareDatetime | None = None
    is_reefer: bool = False
    reefer_temp_c: (
        Annotated[DecimalIn, Field(ge=-70, le=40, max_digits=5, decimal_places=2)] | None
    ) = None

    @model_validator(mode="after")
    def _units(self) -> ContainerCreate:
        weights = (self.tare_weight, self.cargo_weight, self.vgm_weight)
        if any(w is not None for w in weights) and self.weight_unit is None:
            raise ValueError("Give the weight unit (for example KGM) with the weights.")
        return self


class ContainerUpdate(StrictModel):
    booking_id: uuid.UUID | None = None
    container_number: ContainerNumber | None = None
    size_type: SizeType | None = None
    seal_numbers: (
        Annotated[
            list[
                Annotated[
                    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
                ]
            ],
            Field(max_length=10),
        ]
        | None
    ) = None
    tare_weight: Measure | None = None
    cargo_weight: Measure | None = None
    vgm_weight: Measure | None = None
    weight_unit: UnitCode | None = None
    vgm_method: VgmMethod | None = None
    vgm_submitted_at: AwareDatetime | None = None
    is_reefer: bool | None = None
    reefer_temp_c: (
        Annotated[DecimalIn, Field(ge=-70, le=40, max_digits=5, decimal_places=2)] | None
    ) = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> ContainerUpdate:
        for name in ("seal_numbers", "is_reefer"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class ContainerContentCreate(StrictModel):
    shipment_line_id: uuid.UUID
    packages_count: Count
    net_weight: Measure | None = None
    gross_weight: Measure | None = None
    weight_unit: UnitCode | None = None
    volume: Measure | None = None
    volume_unit: UnitCode | None = None

    @model_validator(mode="after")
    def _units(self) -> ContainerContentCreate:
        _weights_have_unit(self.net_weight, self.gross_weight, self.weight_unit, partial=False)
        if self.volume is not None and self.volume_unit is None:
            raise ValueError("Give the volume unit (for example MTQ) with the volume.")
        return self


class ContainerContentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    container_id: uuid.UUID
    shipment_line_id: uuid.UUID
    packages_count: int
    net_weight: Decimal4 | None
    gross_weight: Decimal4 | None
    weight_unit: str | None
    volume: Decimal4 | None
    volume_unit: str | None


class ContainerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    booking_id: uuid.UUID | None
    container_number: str | None
    size_type: str | None
    seal_numbers: list[str]
    tare_weight: Decimal4 | None
    cargo_weight: Decimal4 | None
    vgm_weight: Decimal4 | None
    weight_unit: str | None
    vgm_method: VgmMethod | None
    vgm_submitted_at: datetime | None
    is_reefer: bool
    reefer_temp_c: Decimal | None
    contents: list[ContainerContentRead] = Field(default_factory=list)


# ---------------------------------------------------------------- milestones


class MilestoneRecord(StrictModel):
    code: MilestoneCode
    planned_at: AwareDatetime | None = None
    actual_at: AwareDatetime | None = None
    location: Unlocode | None = None
    source: MilestoneSource = MilestoneSource.MANUAL
    note: LongText | None = None

    @model_validator(mode="after")
    def _has_time(self) -> MilestoneRecord:
        if self.planned_at is None and self.actual_at is None:
            raise ValueError("Give the planned or the actual time.")
        return self


class MilestoneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    code: MilestoneCode
    label: str = ""
    planned_at: datetime | None
    actual_at: datetime | None
    location: str | None
    source: MilestoneSource
    note: str | None

    @model_validator(mode="after")
    def _label(self) -> MilestoneRead:
        self.label = MILESTONE_LABELS.get(self.code.value, self.code.value)
        return self


# ---------------------------------------------------------------- tasks


class TaskCreate(StrictModel):
    title: Name
    detail: Annotated[str, Field(max_length=5000)] | None = None
    assignee_type: TaskAssigneeType = TaskAssigneeType.HUMAN
    assignee_user_id: uuid.UUID | None = None
    due_at: AwareDatetime | None = None
    subject_type: Annotated[str, StringConstraints(pattern=r"^[a-z_]{2,40}$")] | None = None
    subject_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _subject_pair(self) -> TaskCreate:
        if (self.subject_type is None) != (self.subject_id is None):
            raise ValueError("Set the subject type and id together.")
        return self


class TaskUpdate(StrictModel):
    title: Name | None = None
    detail: Annotated[str, Field(max_length=5000)] | None = None
    assignee_user_id: uuid.UUID | None = None
    due_at: AwareDatetime | None = None
    status: TaskStatus | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> TaskUpdate:
        for name in ("title", "status"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID | None
    subject_type: str | None
    subject_id: uuid.UUID | None
    title: str
    detail: str | None
    assignee_type: TaskAssigneeType
    assignee_user_id: uuid.UUID | None
    status: TaskStatus
    due_at: datetime | None
    completed_at: datetime | None
    source: TaskSource
    created_at: datetime


# ---------------------------------------------------------------- detail


class ShipmentDetail(ShipmentRead):
    customer_name: str | None
    stage_label: str
    allowed_transitions: list[ShipmentStage]
    lines: list[ShipmentLineRead]
    bookings: list[BookingRead]
    current_booking: BookingRead | None
    cutoffs: list[CutoffRead]
    containers: list[ContainerRead]
    milestones: list[MilestoneRead]
    open_tasks: list[TaskRead]


# ---------------------------------------------------------------- list and board


class ShipmentRow(BaseModel):
    id: uuid.UUID
    ref: str
    trade_direction: TradeDirection
    stage: ShipmentStage
    risk_level: RiskLevel
    risk_reasons: list[RiskReasonRead]
    customer_id: uuid.UUID
    customer_name: str | None
    destination_country: str
    pol: str | None
    pod: str | None
    etd: datetime | None
    eta: datetime | None
    value_amount: Decimal4 | None
    value_currency: str | None
    vessel_name: str | None
    voyage_no: str | None
    booking_number: str | None
    owner_user_id: uuid.UUID | None
    version: int
    updated_at: datetime


class MoneyTotal(BaseModel):
    currency: str
    amount: Decimal4


class ShipmentGroup(BaseModel):
    key: str | None
    label: str
    count: int
    # One total per currency; amounts in different currencies are never added together.
    totals: list[MoneyTotal]
    # The rows of this page that fall in the group.
    items: list[ShipmentRow]


class ShipmentList(BaseModel):
    items: list[ShipmentRow]
    next_cursor: str | None = None
    group_by: ShipmentGroupBy = ShipmentGroupBy.NONE
    groups: list[ShipmentGroup] | None = None


# ---------------------------------------------------------------- timeline, calendar, map


class GanttBar(BaseModel):
    shipment_id: uuid.UUID
    ref: str
    stage: ShipmentStage
    risk_level: RiskLevel
    customer_name: str | None
    start: datetime
    end: datetime
    etd: datetime | None
    eta: datetime | None
    cutoffs: list[CutoffRead]


class ShipmentGantt(BaseModel):
    window_start: datetime
    window_end: datetime
    bars: list[GanttBar]


class CalendarItem(BaseModel):
    kind: CalendarItemKind
    at: datetime
    shipment_id: uuid.UUID
    ref: str
    label: str
    cutoff_kind: CutoffKind | None = None
    task_id: uuid.UUID | None = None


class CalendarDay(BaseModel):
    date: date
    items: list[CalendarItem]


class ShipmentCalendar(BaseModel):
    week: str
    timezone: str
    start: datetime
    end: datetime
    days: list[CalendarDay]


class MapPort(BaseModel):
    unlocode: str
    name: str | None
    latitude: float | None
    longitude: float | None


class MapShipment(BaseModel):
    id: uuid.UUID
    ref: str
    stage: ShipmentStage
    risk_level: RiskLevel
    etd: datetime | None
    eta: datetime | None
    # From live tracking, when the shipment is tracked (ADR 0056).
    vessel_position: TrackingMapPosition | None = None
    latest_event: TrackingMapEvent | None = None


class MapLane(BaseModel):
    pol: MapPort
    pod: MapPort
    shipment_count: int
    shipments: list[MapShipment]


class ShipmentMap(BaseModel):
    lanes: list[MapLane]
    # Active shipments without both ports yet.
    unplaced_count: int


class TimelineItem(BaseModel):
    kind: TimelineItemKind
    at: datetime
    type: str
    label: str
    actor_type: ActorType | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ShipmentTimeline(BaseModel):
    shipment_id: uuid.UUID
    items: list[TimelineItem]


class ShipmentFilters(BaseModel):
    """Parsed list filters (query string)."""

    stage: list[ShipmentStage] = Field(default_factory=list)
    risk: list[RiskLevel] = Field(default_factory=list)
    customer_id: uuid.UUID | None = None
    cargo: ProductCategory | None = None
    trade_direction: TradeDirection | None = None
    q: str | None = None

    @field_validator("q")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None
