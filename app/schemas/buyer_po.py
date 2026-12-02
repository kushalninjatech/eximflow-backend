"""Buyer purchase orders on a sales order and their comparison with the quotation (ADR 0136;
SO-03, SO-02h). Prices to customers: visible to every reader (ADR 0025). Amounts and quantities
are strings on the wire."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.core import copy
from app.core.order_constants import IncotermCode, PaymentMethod
from app.core.sell_constants import (
    BaselineKind,
    BuyerPoStatus,
    CaptureMethod,
    DifferenceCode,
    DifferenceDecision,
    DifferenceSeverity,
    DifferenceStatus,
)
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, ShortText, StrictModel, UnitCode

Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Amount = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Terms = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
DocName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class BuyerPoLineIn(StrictModel):
    description: Description
    item_code: Code | None = None
    # Our product, when the person knows it (else lines match by code, description or position).
    product_id: uuid.UUID | None = None
    # Map the line to a quoted line by its number (overrides automatic matching).
    quotation_line_no: Annotated[int, Field(ge=1, le=500)] | None = None
    quantity: Quantity
    unit: UnitCode
    unit_price: Amount | None = None
    amount: Amount | None = None
    delivery_date: date | None = None


class _Terms(StrictModel):
    po_number: Code | None = None
    po_date: date | None = None
    currency: CurrencyCode | None = None
    incoterm: IncotermCode | None = None
    incoterm_place: ShortText | None = None
    payment_terms: Terms | None = None
    payment_method: PaymentMethod | None = None
    latest_ship_date: date | None = None
    partial_shipment_allowed: bool | None = None
    transhipment_allowed: bool | None = None
    documents_required: Annotated[list[DocName], Field(max_length=30)] = Field(default_factory=list)
    marking: LongText | None = None
    notes: LongText | None = None
    total_amount: Amount | None = None


class BuyerPoCreate(_Terms):
    """The PO's terms and lines as typed by a person (SO-03). `document_id` names the PO file on
    the sales order (uploaded, or saved from an inbox attachment)."""

    document_id: uuid.UUID | None = None
    lines: Annotated[list[BuyerPoLineIn], Field(min_length=1, max_length=100)]


class BuyerPoUpdate(StrictModel):
    """Corrections to the current capture; only fields sent change. Saving marks the capture as
    checked by a person (an empty body confirms an AI reading as it is)."""

    po_number: Code | None = None
    po_date: date | None = None
    currency: CurrencyCode | None = None
    incoterm: IncotermCode | None = None
    incoterm_place: ShortText | None = None
    payment_terms: Terms | None = None
    payment_method: PaymentMethod | None = None
    latest_ship_date: date | None = None
    partial_shipment_allowed: bool | None = None
    transhipment_allowed: bool | None = None
    documents_required: Annotated[list[DocName], Field(max_length=30)] | None = None
    marking: LongText | None = None
    notes: LongText | None = None
    total_amount: Amount | None = None
    lines: Annotated[list[BuyerPoLineIn], Field(min_length=1, max_length=100)] | None = None


class BuyerPoExtract(StrictModel):
    """Read the PO document with AI (Document reading)."""

    document_id: uuid.UUID


class DifferenceDecisionIn(StrictModel):
    difference_id: uuid.UUID
    decision: Literal[DifferenceDecision.ACCEPTED, DifferenceDecision.REJECTED]
    note: Note | None = None

    @model_validator(mode="after")
    def _say_what(self) -> DifferenceDecisionIn:
        if self.decision is DifferenceDecision.REJECTED and not self.note:
            raise ValueError(copy.BUYER_PO["reject_needs_note"])
        return self


class BuyerPoDecisions(StrictModel):
    items: Annotated[list[DifferenceDecisionIn], Field(min_length=1, max_length=200)]


class EvidenceRead(BaseModel):
    """Where an AI-read value came from (hard rule 5)."""

    quote: str
    page: int | None
    found: bool
    bbox: list[float] | None = None
    confidence: float


class BuyerPoLineRead(BaseModel):
    id: uuid.UUID
    line_no: int
    description: str
    item_code: str | None
    product_id: uuid.UUID | None
    quotation_line_no: int | None
    quantity: Decimal4
    unit: str
    unit_price: Decimal4 | None
    amount: Decimal4 | None
    delivery_date: date | None
    evidence: dict[str, EvidenceRead] = Field(default_factory=dict)


class DifferenceRead(BaseModel):
    id: uuid.UUID
    code: DifferenceCode
    field: str
    line_no: int | None
    quoted: str | None
    ordered: str | None
    severity: DifferenceSeverity
    message: str
    status: DifferenceStatus
    decision: DifferenceDecision
    decision_label: str
    decision_note: str | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    # Blocking and warning differences need a decision; information never does.
    needs_decision: bool


class ComparisonSummary(BaseModel):
    blocking: int
    warning: int
    info: int
    pending: int
    accepted: int
    rejected: int
    # Whether the order may be confirmed on this PO, and why not.
    can_confirm: bool
    reasons: list[str]


class BuyerPoRead(BaseModel):
    id: uuid.UUID
    sales_order_id: uuid.UUID
    revision_no: int
    status: BuyerPoStatus
    capture_method: CaptureMethod
    baseline_kind: BaselineKind
    baseline_ref: str | None
    quotation_id: uuid.UUID | None
    document_id: uuid.UUID | None
    # `upload` or `inbox` (saved from an email attachment); null without a file.
    document_source: Literal["upload", "inbox"] | None
    po_number: str | None
    po_date: date | None
    currency: str | None
    incoterm: str | None
    incoterm_place: str | None
    payment_terms: str | None
    payment_method: str | None
    latest_ship_date: date | None
    partial_shipment_allowed: bool | None
    transhipment_allowed: bool | None
    documents_required: list[str]
    marking: str | None
    notes: str | None
    total_amount: Decimal4 | None
    lines: list[BuyerPoLineRead]
    # AI readings: evidence per value, the run, the model and prompt version, the confidence.
    evidence: dict[str, Any]
    ai_run_id: uuid.UUID | None
    model: str | None
    prompt_version: str | None
    confidence: Decimal4 | None
    read_issues: list[str]
    reviewed_at: datetime | None
    reviewed_by: uuid.UUID | None
    compared_at: datetime | None
    differences: list[DifferenceRead]
    summary: ComparisonSummary
    created_at: datetime
    updated_at: datetime
    version: int
