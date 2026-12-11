"""Customs: broker jobs, checklist review and declarations (ADR 0098; CUS-01…05)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.approval_constants import ApprovalRoute, RouteReason
from app.core.constants import Channel, TradeDirection
from app.core.customs_constants import (
    ChecklistDecision,
    ChecklistStatus,
    CustomsDeclarationStatus,
    CustomsEffect,
    DeclarationTransition,
    DocumentSentVia,
    FieldKind,
)
from app.schemas.common import (
    CountryCode,
    CurrencyCode,
    Decimal4,
    PositiveMoney,
    StrictModel,
    UnitCode,
    _no_float,
)

Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Ref64 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
TypeCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$"),
]
# Pack field values: text, yes/no, whole numbers; decimals as strings so they stay exact.
PackValue = Annotated[str | bool | int | None, BeforeValidator(_no_float)]
PackData = Annotated[dict[str, PackValue], Field(max_length=50)]


def _fixed6(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.000001")), "f")


RateIn = Annotated[
    Decimal, BeforeValidator(_no_float), Field(gt=0, max_digits=18, decimal_places=6)
]
Rate6 = Annotated[Decimal, PlainSerializer(_fixed6, return_type=str, when_used="json")]


# ---------------------------------------------------------------- customs job (CUS-02)


class DocumentSentIn(StrictModel):
    document_id: uuid.UUID
    sent_on: date
    via: DocumentSentVia = DocumentSentVia.EMAIL
    note: Note | None = None


class ChargeIn(StrictModel):
    description: Text200
    currency: CurrencyCode
    amount: PositiveMoney
    tax_amount: PositiveMoney | None = None
    invoice_ref: Ref64 | None = None


class CustomsJobUpdate(StrictModel):
    """`PUT` replaces the whole job (send what the panel shows)."""

    broker_id: uuid.UUID | None = None
    broker_job_ref: Ref64 | None = None
    documents_sent: Annotated[list[DocumentSentIn], Field(max_length=100)] = Field(
        default_factory=list
    )
    charges: Annotated[list[ChargeIn], Field(max_length=50)] = Field(default_factory=list)
    notes: Note | None = None


class DocumentSentRead(BaseModel):
    document_id: uuid.UUID
    file_name: str | None
    sent_on: date
    via: DocumentSentVia
    note: str | None


class ChargeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    description: str
    currency: str
    amount: Decimal4
    tax_amount: Decimal4 | None
    invoice_ref: str | None


class MoneyTotal(BaseModel):
    currency: str
    amount: Decimal4
    tax_amount: Decimal4


class CorrectionIn(StrictModel):
    field: Text200
    found: Note | None = None
    expected: Note | None = None
    note: Note | None = None


class CorrectionRead(BaseModel):
    field: str
    found: str | None = None
    expected: str | None = None
    note: str | None = None


class ChecklistRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version_no: int
    document_id: uuid.UUID
    file_name: str | None = None
    status: ChecklistStatus
    note: str | None
    corrections: list[CorrectionRead]
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None
    created_by: uuid.UUID | None
    created_at: datetime


class ChecklistDecisionIn(StrictModel):
    decision: ChecklistDecision
    corrections: Annotated[list[CorrectionIn], Field(max_length=100)] = Field(default_factory=list)
    note: Note | None = None

    @model_validator(mode="after")
    def _return_needs_corrections(self) -> ChecklistDecisionIn:
        if self.decision is ChecklistDecision.RETURN and not self.corrections:
            raise ValueError("Returning a checklist needs at least one correction.")
        if self.decision is ChecklistDecision.APPROVE and self.corrections:
            raise ValueError("An approved checklist has no corrections.")
        return self


class DeclarationSummary(BaseModel):
    id: uuid.UUID
    type_code: str
    type_name: str
    number: str | None
    declaration_date: date | None
    status: CustomsDeclarationStatus
    cleared_on: date | None
    exited_on: date | None


class CustomsJobRead(BaseModel):
    """The CHA job panel (CUS-02). `version` 0 means no job yet: `PUT` with `If-Match: W/"0"`."""

    id: uuid.UUID | None
    shipment_id: uuid.UUID
    exists: bool
    broker_id: uuid.UUID | None
    broker_name: str | None
    broker_job_ref: str | None
    documents_sent: list[DocumentSentRead]
    charges: list[ChargeRead]
    charge_totals: list[MoneyTotal]
    # False when the caller's role hides costs: `charges` and `charge_totals` are then empty
    # because they are hidden, not because there are none (ADR 0145).
    costs_visible: bool = True
    notes: str | None
    checklists: list[ChecklistRead]
    checklist_status: ChecklistStatus | None
    declarations: list[DeclarationSummary]
    version: int
    created_at: datetime | None
    updated_at: datetime | None


# ---------------------------------------------------------------- declarations (CUS-01/04/05)


# --- #971 duty inputs
LevyRate = Annotated[
    Decimal, BeforeValidator(_no_float), Field(ge=0, le=1000, max_digits=9, decimal_places=4)
]
LevyCodeKey = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,31}$"),
]
LevyRates = Annotated[dict[LevyCodeKey, LevyRate], Field(max_length=30)]


def _unique_levy_codes(value: object) -> object:
    """`bcd` and `BCD` are the same levy: sending both is an error, not a silent overwrite."""
    if isinstance(value, dict):
        codes = [k.strip().upper() if isinstance(k, str) else k for k in value]
        if len(set(codes)) != len(codes):
            raise ValueError("Each levy code appears once.")
    return value


class DutyAdditionIn(StrictModel):
    """Freight or insurance, in the declaration currency or the customs currency."""

    amount: PositiveMoney
    currency: CurrencyCode


class DutyAdditionRead(BaseModel):
    amount: Decimal4
    currency: str


class LevyInputRead(BaseModel):
    code: str
    name: str
    rate: Decimal4 | None  # the pack's rate; None: enter it per line
    recoverable: bool | None


class DutyInputsRead(BaseModel):
    basis: Literal["CIF", "CFR", "FOB"]
    # declared value basis -> what to add to reach `basis`
    additions: dict[str, list[Literal["freight", "insurance"]]]
    levies: list[LevyInputRead]  # the pack's order


# --- end #971


class DeclarationLineIn(StrictModel):
    line_no: Annotated[int, Field(ge=1, le=9999)] | None = None
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    tariff_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)] | None = (
        None
    )
    quantity: PositiveMoney | None = None
    quantity_unit: UnitCode | None = None
    value: PositiveMoney | None = None
    product_id: uuid.UUID | None = None
    data: PackData = Field(default_factory=dict)
    # --- #971 duty inputs (import declarations of a pack with a customs valuation)
    levy_rates: LevyRates = Field(default_factory=dict)
    origin_country: CountryCode | None = None

    @field_validator("levy_rates", mode="before")
    @classmethod
    def _one_rate_per_levy(cls, value: object) -> object:
        return _unique_levy_codes(value)

    @model_validator(mode="after")
    def _quantity_has_unit(self) -> DeclarationLineIn:
        if (self.quantity is None) != (self.quantity_unit is None):
            raise ValueError("A quantity needs its unit (and a unit its quantity).")
        return self


class _DeclarationFields(StrictModel):
    number: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=35)] | None
    ) = None
    declaration_date: date | None = None
    customs_office: (
        Annotated[
            str,
            BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
            StringConstraints(min_length=2, max_length=16),
        ]
        | None
    ) = None
    value_basis: Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)] | None = (
        None
    )
    currency: CurrencyCode | None = None
    value: PositiveMoney | None = None
    exchange_rate: RateIn | None = None
    base_value: PositiveMoney | None = None
    data: PackData = Field(default_factory=dict)
    notes: Note | None = None
    # --- #971 duty inputs: added to the declared value up to the pack's basis
    freight: DutyAdditionIn | None = None
    insurance: DutyAdditionIn | None = None


class DeclarationCreate(_DeclarationFields):
    shipment_id: uuid.UUID
    type_code: TypeCode
    # The jurisdiction whose pack validates it; default: the shipment's origin (export) or
    # destination (import), else the workspace's country.
    country: CountryCode | None = None
    lines: Annotated[list[DeclarationLineIn], Field(max_length=500)] = Field(default_factory=list)


class DeclarationUpdate(_DeclarationFields):
    """Only the fields sent change; `lines` (when sent) replace all lines."""

    lines: Annotated[list[DeclarationLineIn], Field(max_length=500)] | None = None


class DeclarationEventIn(StrictModel):
    kind: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    date: date
    ref: Ref64 | None = None
    note: Note | None = None


class DeclarationTransitionIn(StrictModel):
    to: DeclarationTransition
    reason: Reason


class DeclarationLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    line_no: int
    description: str
    tariff_code: str | None
    quantity: Decimal4 | None
    quantity_unit: str | None
    value: Decimal4 | None
    product_id: uuid.UUID | None
    data: dict[str, str | bool | int | None]
    levy_rates: dict[str, Decimal4] = Field(default_factory=dict)  # --- #971
    origin_country: str | None = None  # --- #971


class DeclarationEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    kind_name: str = ""
    effect: CustomsEffect
    occurred_on: date
    ref: str | None
    note: str | None
    created_by: uuid.UUID | None
    created_at: datetime


class IssueRead(BaseModel):
    field: str
    code: str
    message: str


class DeclarationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID
    shipment_ref: str | None = None
    country: str
    type_code: str
    type_name: str = ""
    trade_direction: TradeDirection
    status: CustomsDeclarationStatus
    status_since: datetime
    number: str | None
    declaration_date: date | None
    customs_office: str | None
    value_basis: str | None
    currency: str | None
    value: Decimal4 | None
    exchange_rate: Rate6 | None
    base_currency: str
    base_value: Decimal4 | None
    data: dict[str, str | bool | int | None]
    freight: DutyAdditionRead | None = None  # --- #971
    insurance: DutyAdditionRead | None = None  # --- #971
    lines: list[DeclarationLineRead] = Field(default_factory=list)
    events: list[DeclarationEventRead] = Field(default_factory=list)
    cleared_on: date | None
    exited_on: date | None
    exit_ref: str | None
    cancel_reason: str | None
    notes: str | None
    # Pack facts (IN: RoDTEP / drawback claimed, LEO, EGM): the register's scheme column.
    facts: dict[str, str | bool | None] = Field(default_factory=dict)
    warnings: list[IssueRead] = Field(default_factory=list)
    version: int
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------- pack schema (CUS-04/06)


class FieldChoiceRead(BaseModel):
    value: str
    label: str


class FieldSpecRead(BaseModel):
    key: str
    label: str
    kind: FieldKind
    required: bool
    choices: list[FieldChoiceRead]
    hint: str


class EventKindRead(BaseModel):
    code: str
    name: str
    effect: CustomsEffect
    ref_label: str | None
    ref_required: bool


class DeclarationTypeRead(BaseModel):
    country: str
    code: str
    name: str
    direction: TradeDirection
    system: str | None
    base_currency: str
    number_label: str
    number_hint: str
    office_label: str
    office_hint: str
    value_basis: str | None
    value_basis_label: str
    fields: list[FieldSpecRead]
    line_fields: list[FieldSpecRead]
    events: list[EventKindRead]
    notes: list[str]
    # --- #971: what the bill of entry needs for the duty computation; None for export types
    # and packs without a customs valuation in force today.
    duty_inputs: DutyInputsRead | None = None


Direction = Literal["export", "import"]


# --- #702 checklist correction note
class CorrectionNoteIn(StrictModel):
    note: Note | None = None


class CorrectionNoteRead(BaseModel):
    approval_id: uuid.UUID
    route: ApprovalRoute
    route_reason: RouteReason
    status: str
    recipient_party_id: uuid.UUID
    channel: Channel
    created: bool


# --- end #702
