"""Letters of credit from SWIFT MT700 text, and their amendments (MT707)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.rules_constants import LCAmendmentStatus, LCConditionKind, LCStatus, ShipmentTerm
from app.schemas.common import Decimal4, StrictModel

SwiftText = Annotated[str, Field(min_length=10, max_length=100_000)]


class LCCreate(StrictModel):
    mt700: SwiftText
    shipment_id: uuid.UUID | None = None
    sales_order_id: uuid.UUID | None = None
    status: Literal[LCStatus.DRAFT_RECEIVED, LCStatus.RECEIVED] = LCStatus.RECEIVED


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
    lc_number: str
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
    version: int
    created_at: datetime
    updated_at: datetime
    documents: list[LCRequiredDocumentRead] = Field(default_factory=list)
    conditions: list[LCConditionRead] = Field(default_factory=list)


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
