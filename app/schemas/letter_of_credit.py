"""Letters of credit from SWIFT MT700 text, and their amendments (MT707)."""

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
    StringConstraints,
    model_validator,
)

from app.core.bank_constants import BankRoute, BankSubmissionStatus, LCLinkType, ScrutinyDecision
from app.core.rules_constants import (
    LCAmendmentStatus,
    LCConditionKind,
    LCRole,
    LCStatus,
    ShipmentTerm,
)
from app.schemas.common import CurrencyCode, Decimal4, StrictModel, _no_float
from app.schemas.lc_terms_sheet import DeviationRead, TermsSheetRef

SwiftText = Annotated[str, Field(min_length=10, max_length=100_000)]
LCNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=35)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]
Amount = Annotated[
    Decimal, BeforeValidator(_no_float), Field(gt=0, max_digits=18, decimal_places=4)
]
Pct = Annotated[
    Decimal, BeforeValidator(_no_float), Field(ge=0, le=100, max_digits=5, decimal_places=2)
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

# MT700-shaped terms a person can enter or edit by hand (ADR 0099 §1-2).
TERM_FIELDS: tuple[str, ...] = (
    "lc_number",
    "sequence",
    "form",
    "issue_date",
    "applicable_rules",
    "expiry_date",
    "expiry_place",
    "issuing_bank",
    "applicant",
    "beneficiary",
    "currency",
    "amount",
    "tolerance_plus_pct",
    "tolerance_minus_pct",
    "additional_amounts",
    "available_with_by",
    "draft_terms",
    "drawee",
    "mixed_payment",
    "deferred_payment",
    "partial_shipments",
    "partial_shipments_text",
    "transhipment",
    "transhipment_text",
    "place_of_receipt",
    "port_of_loading",
    "port_of_discharge",
    "final_destination",
    "latest_shipment_date",
    "shipment_period",
    "goods_description",
    "documents_required_text",
    "additional_conditions_text",
    "charges",
    "presentation_days",
    "presentation_text",
    "confirmation",
    "reimbursing_bank",
    "advise_through",
    "instructions",
    "sender_to_receiver",
)
REQUIRED_TERMS: tuple[str, ...] = ("lc_number", "expiry_date", "currency", "amount")


class LCTermsIn(StrictModel):
    lc_number: LCNumber | None = None  # 20
    sequence: Annotated[str, StringConstraints(max_length=10)] | None = None  # 27
    form: Short | None = None  # 40A
    issue_date: date | None = None  # 31C
    applicable_rules: Short | None = None  # 40E
    expiry_date: date | None = None  # 31D
    expiry_place: Short | None = None  # 31D
    issuing_bank: Long | None = None  # 51a
    applicant: Long | None = None  # 50
    beneficiary: Long | None = None  # 59
    currency: CurrencyCode | None = None  # 32B
    amount: Amount | None = None  # 32B
    tolerance_plus_pct: Pct | None = None  # 39A
    tolerance_minus_pct: Pct | None = None  # 39A
    additional_amounts: Long | None = None  # 39C
    available_with_by: Long | None = None  # 41a
    draft_terms: Long | None = None  # 42C
    drawee: Long | None = None  # 42a
    mixed_payment: Long | None = None  # 42M
    deferred_payment: Long | None = None  # 42P
    partial_shipments: ShipmentTerm | None = None  # 43P
    partial_shipments_text: Long | None = None
    transhipment: ShipmentTerm | None = None  # 43T
    transhipment_text: Long | None = None
    place_of_receipt: Long | None = None  # 44A
    port_of_loading: Long | None = None  # 44E
    port_of_discharge: Long | None = None  # 44F
    final_destination: Long | None = None  # 44B
    latest_shipment_date: date | None = None  # 44C
    shipment_period: Long | None = None  # 44D
    goods_description: Long | None = None  # 45A
    documents_required_text: Long | None = None  # 46A
    additional_conditions_text: Long | None = None  # 47A
    charges: Long | None = None  # 71D
    presentation_days: Annotated[int, Field(ge=0, le=365)] | None = None  # 48
    presentation_text: Long | None = None  # 48
    confirmation: Short | None = None  # 49
    reimbursing_bank: Long | None = None  # 53a
    advise_through: Long | None = None  # 57a
    instructions: Long | None = None  # 78
    sender_to_receiver: Long | None = None  # 72Z


class LCCreate(LCTermsIn):
    """Either `mt700` (pasted SWIFT text, parsed) or the terms entered by hand, never both."""

    mt700: SwiftText | None = None
    shipment_id: uuid.UUID | None = None
    sales_order_id: uuid.UUID | None = None
    # --- #349 import lc: an applicant LC starts as `application_draft` (the default for it).
    status: Literal[LCStatus.DRAFT_RECEIVED, LCStatus.RECEIVED, LCStatus.APPLICATION_DRAFT] = (
        LCStatus.RECEIVED
    )
    role: LCRole = LCRole.BENEFICIARY
    purchase_order_id: uuid.UUID | None = None
    beneficiary_party_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_source(self) -> LCCreate:
        given = [f for f in TERM_FIELDS if getattr(self, f) is not None]
        if self.mt700 is not None and given:
            raise ValueError("Send the MT700 text or the terms by hand, not both.")
        if self.mt700 is None:
            # An application has no LC number until the bank issues it (ADR 0397 §2).
            optional = {"lc_number"} if self.role is LCRole.APPLICANT else set()
            missing = [f for f in REQUIRED_TERMS if getattr(self, f) is None and f not in optional]
            if missing:
                raise ValueError(f"Missing for an LC entered by hand: {', '.join(missing)}.")
        return self

    # --- #349 import lc
    @model_validator(mode="after")
    def _role_shape(self) -> LCCreate:
        if self.role is LCRole.BENEFICIARY:
            if self.purchase_order_id is not None or self.beneficiary_party_id is not None:
                raise ValueError(
                    "A purchase order and a beneficiary party belong on an import LC "
                    "(role applicant)."
                )
            if self.status is LCStatus.APPLICATION_DRAFT:
                raise ValueError("An export LC starts as draft_received or received.")
            return self
        if self.sales_order_id is not None or self.shipment_id is not None:
            raise ValueError(
                "An import LC is linked to its purchase order, not a sales order or shipment."
            )
        if "status" not in self.model_fields_set:
            self.status = LCStatus.APPLICATION_DRAFT
        elif self.status is not LCStatus.APPLICATION_DRAFT:
            raise ValueError("An import LC starts as an application draft.")
        return self


class LCUpdate(LCTermsIn):
    """Only the fields sent change. The LC number, expiry, currency and amount can't be removed."""

    @model_validator(mode="after")
    def _keep_required(self) -> LCUpdate:
        cleared = [
            f for f in REQUIRED_TERMS if f in self.model_fields_set and getattr(self, f) is None
        ]
        if cleared:
            raise ValueError(f"These can be changed but not removed: {', '.join(cleared)}.")
        return self


MoneyOrZero = Annotated[
    Decimal, BeforeValidator(_no_float), Field(ge=0, max_digits=18, decimal_places=4)
]
OPENING_LC_STATUSES = (
    LCStatus.RECEIVED,
    LCStatus.UNDER_REVIEW,
    LCStatus.AMENDMENT_REQUESTED,
    LCStatus.ACCEPTED,
    LCStatus.UTILIZED,
)


class LCOpening(StrictModel):
    """Where an LC stood when the workspace started (an open-balance import, ADR 0114 §4): drawn
    and settled before, and its review status (an ended LC isn't open)."""

    drawn: MoneyOrZero = Decimal(0)
    settled: MoneyOrZero = Decimal(0)
    status: LCStatus = LCStatus.ACCEPTED
    reason: Reason

    @model_validator(mode="after")
    def _consistent(self) -> LCOpening:
        if self.settled > self.drawn:
            raise ValueError("Settled can't be more than drawn.")
        if self.status not in OPENING_LC_STATUSES:
            raise ValueError("An open LC is received, under review, accepted or utilized.")
        return self


class LCTransitionIn(StrictModel):
    to: LCStatus
    reason: Reason | None = None


class LCRequiredDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    document_type_code: str
    originals: int | None
    copies: int | None
    full_set: bool
    issuer: str | None
    required_fields: dict[str, str | bool | int]
    is_risky: bool
    raw_clause: str


class LCConditionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position: int
    applies_to: list[str]
    kind: LCConditionKind
    params: dict[str, str | bool | int]
    is_risky: bool
    raw_clause: str


class LCRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: uuid.UUID | None
    sales_order_id: uuid.UUID | None
    status: LCStatus
    lc_number: str | None  # None on an import LC the bank hasn't issued yet (ADR 0397)
    sequence: str | None
    form: str | None
    issue_date: date | None
    applicable_rules: str | None
    expiry_date: date
    expiry_place: str | None
    issuing_bank: str | None
    applicant: str | None
    beneficiary: str | None
    currency: str
    amount: Decimal4
    tolerance_plus_pct: Decimal4
    tolerance_minus_pct: Decimal4
    additional_amounts: str | None
    available_with_by: str | None
    draft_terms: str | None
    drawee: str | None
    mixed_payment: str | None
    deferred_payment: str | None
    partial_shipments: ShipmentTerm | None
    partial_shipments_text: str | None
    transhipment: ShipmentTerm | None
    transhipment_text: str | None
    place_of_receipt: str | None
    port_of_loading: str | None
    port_of_discharge: str | None
    final_destination: str | None
    latest_shipment_date: date | None
    shipment_period: str | None
    goods_description: str | None
    documents_required_text: str | None
    additional_conditions_text: str | None
    charges: str | None
    presentation_days: int
    presentation_text: str | None
    confirmation: str | None
    reimbursing_bank: str | None
    advise_through: str | None
    instructions: str | None
    sender_to_receiver: str | None
    tags: dict[str, str]
    parse_warnings: list[str]
    amendment_count: int
    status_reason: str | None = None
    status_changed_at: datetime | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    documents: list[LCRequiredDocumentRead] = Field(default_factory=list)
    conditions: list[LCConditionRead] = Field(default_factory=list)
    # ADR 0099: how it was entered, what is drawn, countdowns, links and the moves on offer.
    source: Literal["mt700", "manual"] = "mt700"
    utilised_amount: Decimal4 | None = None
    balance: Decimal4 | None = None
    # Drawn and settled before the workspace started (an imported open LC, ADR 0114 §4); part of
    # `utilised_amount`.
    opening_drawn_amount: Decimal4 = Decimal(0)
    opening_settled_amount: Decimal4 = Decimal(0)
    days_to_expiry: int | None = None
    days_to_latest_shipment: int | None = None
    links: list[LCLinkRead] = Field(default_factory=list)
    transitions: list[LCStatus] = Field(default_factory=list)
    # --- #349 import lc (ADR 0397): which side we are, the import PO and the supplier.
    role: LCRole = LCRole.BENEFICIARY
    purchase_order_id: uuid.UUID | None = None
    purchase_order_ref: str | None = None
    beneficiary_party_id: uuid.UUID | None = None
    beneficiary_party_name: str | None = None


class LCLinkCreate(StrictModel):
    subject_type: LCLinkType
    subject_id: uuid.UUID


class LCLinkRead(BaseModel):
    """`id` is None for a shipment that names this LC itself (its `lc_id`) without a link."""

    id: uuid.UUID | None
    subject_type: LCLinkType
    subject_id: uuid.UUID
    ref: str | None
    created_at: datetime | None


class ScrutinyItemIn(StrictModel):
    clause_key: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=16)
    ]
    decision: ScrutinyDecision
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None
    proposed_text: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000)] | None
    ) = None


class ScrutinyUpdate(StrictModel):
    """Replaces every decision: clauses left out go back to pending."""

    items: Annotated[list[ScrutinyItemIn], Field(max_length=300)]


class ScrutinyItemRead(BaseModel):
    clause_key: str
    tag: str
    label: str
    text: str
    flags: list[str]
    flag_labels: list[str]
    decision: ScrutinyDecision | None
    comment: str | None
    proposed_text: str | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    # Decided on text that has changed since: review it again.
    stale: bool
    # Where this clause grants less than the terms sheet we sent the buyer (ADR 0137).
    deviations: list[DeviationRead] = Field(default_factory=list)


class ScrutinySummary(BaseModel):
    total: int
    ok: int
    amend: int
    accept_risk: int
    pending: int
    stale: int
    # Deviations from the terms sheet, on clauses or on terms the LC leaves out.
    deviations: int = 0


class ScrutinyRead(BaseModel):
    lc_id: uuid.UUID
    version: int
    complete: bool
    summary: ScrutinySummary
    items: list[ScrutinyItemRead]
    # The terms sheet the LC was compared with, when one covers its orders (ADR 0137).
    terms_sheet: TermsSheetRef | None = None
    # Deviations on terms the LC doesn't carry as a clause (e.g. no 39A where we asked for one).
    other_deviations: list[DeviationRead] = Field(default_factory=list)


class DrawingRead(BaseModel):
    id: uuid.UUID
    ref: str
    route: BankRoute
    status: BankSubmissionStatus
    currency: str
    amount: Decimal4
    counts_as_drawn: bool
    submitted_on: date | None
    acceptance_date: date | None
    maturity_date: date | None
    settled_on: date | None
    settled_amount: Decimal4 | None


class UtilisationRead(BaseModel):
    lc_id: uuid.UUID
    lc_number: str | None
    status: LCStatus
    currency: str
    amount: Decimal4
    tolerance_plus_pct: Decimal4
    tolerance_minus_pct: Decimal4
    maximum_amount: Decimal4
    minimum_full_drawing: Decimal4
    # Drawings recorded here plus what was drawn before the workspace started (ADR 0114 §4).
    drawn_amount: Decimal4
    settled_amount: Decimal4
    opening_drawn_amount: Decimal4 = Decimal(0)
    opening_settled_amount: Decimal4 = Decimal(0)
    balance: Decimal4
    utilised_pct: Decimal4
    partial_shipments: ShipmentTerm | None
    expiry_date: date
    latest_shipment_date: date | None
    presentation_days: int
    days_to_expiry: int
    days_to_latest_shipment: int | None
    drawings: list[DrawingRead]
    links: list[LCLinkRead]


class LCAmendmentCreate(StrictModel):
    mt707: SwiftText


class LCAmendmentDecision(StrictModel):
    note: Annotated[str, Field(max_length=2000)] | None = None


class LCAmendmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lc_id: uuid.UUID
    amendment_no: int
    date_of_amendment: date | None
    changes: dict[str, dict[str, str | int | None]]
    unsupported_tags: list[str]
    status: LCAmendmentStatus
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None
    created_at: datetime


# --- #349 import lc (ADR 0397)
class LCFromPurchaseOrder(StrictModel):
    """An LC application for an import purchase order: the requested expiry; everything else is
    pre-filled from the PO and the supplier."""

    expiry_date: date
    expiry_place: Short | None = None
    latest_shipment_date: date | None = None


class LCApplicationSubmitted(BaseModel):
    """202 to `{to: "applied"}` on an import LC: the approval that will move it."""

    approval_id: uuid.UUID
    status: LCStatus


# --- end #349
