"""Samples (ADR 0137): request, dispatch, feedback, conversion to a quotation. Amounts and
quantities are strings on the wire; costs are null with `costs_visible: false` for roles that may
not see costs (ADR 0025)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core import copy
from app.core.order_constants import IncotermCode
from app.core.sell_constants import SampleFeedback, SampleStatus
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, ShortText, StrictModel, UnitCode

Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Amount = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
Tracking = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Courier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class SampleLineIn(StrictModel):
    product_id: uuid.UUID | None = None
    description: Description
    quantity: Quantity
    unit: UnitCode
    notes: Note | None = None


class _Costs(StrictModel):
    cost_currency: CurrencyCode | None = None
    goods_cost: Amount | None = None
    courier_cost: Amount | None = None


class SampleCreate(_Costs):
    customer_id: uuid.UUID
    requirement_id: uuid.UUID | None = None
    requested_on: date | None = None
    required_by: date | None = None
    purpose: Note | None = None
    ship_to: LongText | None = None
    notes: LongText | None = None
    lines: Annotated[list[SampleLineIn], Field(min_length=1, max_length=50)]


class SampleUpdate(_Costs):
    """Only fields sent change. Lines and the request change while the sample is requested or
    prepared; costs, notes and the feedback date at any time until it is closed."""

    required_by: date | None = None
    purpose: Note | None = None
    ship_to: LongText | None = None
    notes: LongText | None = None
    feedback_due_on: date | None = None
    lines: Annotated[list[SampleLineIn], Field(min_length=1, max_length=50)] | None = None


class SampleTransition(StrictModel):
    to: Literal[SampleStatus.REQUESTED, SampleStatus.PREPARED, SampleStatus.CANCELLED]
    reason: Note | None = None


class SampleDispatch(StrictModel):
    courier_name: Courier
    tracking_number: Tracking | None = None
    dispatched_on: date | None = None
    # When to ask for feedback (default: 14 days after dispatch).
    feedback_due_on: date | None = None
    courier_cost: Amount | None = None
    cost_currency: CurrencyCode | None = None


class SampleFeedbackIn(StrictModel):
    outcome: SampleFeedback
    notes: LongText | None = None
    received_on: date | None = None

    @model_validator(mode="after")
    def _why_rejected(self) -> SampleFeedbackIn:
        if self.outcome is SampleFeedback.REJECTED and not self.notes:
            raise ValueError(copy.SAMPLES["feedback_needs_notes"])
        return self


class ConvertLineIn(StrictModel):
    sample_line_id: uuid.UUID
    quantity: Quantity
    unit: UnitCode | None = None
    unit_price: Amount | None = None


class SampleConvert(StrictModel):
    """The quotation's commercial terms and, per sample line, the quantity to quote."""

    currency: CurrencyCode
    incoterm: IncotermCode
    incoterm_place: ShortText | None = None
    valid_until: date | None = None
    lines: Annotated[list[ConvertLineIn], Field(min_length=1, max_length=50)]


class SampleLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    line_no: int
    product_id: uuid.UUID | None
    description: str
    quantity: Decimal4
    unit: str
    notes: str | None


class SampleRead(BaseModel):
    id: uuid.UUID
    ref: str
    status: SampleStatus
    status_label: str
    customer_id: uuid.UUID
    customer_name: str | None
    requirement_id: uuid.UUID | None
    requested_on: date
    required_by: date | None
    purpose: str | None
    ship_to: str | None
    notes: str | None
    prepared_on: date | None
    courier_name: str | None
    tracking_number: str | None
    dispatched_on: date | None
    feedback_due_on: date | None
    feedback_outcome: SampleFeedback | None
    feedback_notes: str | None
    feedback_on: date | None
    quotation_id: uuid.UUID | None
    quotation_ref: str | None
    status_reason: str | None
    lines: list[SampleLineRead]
    # Costs (ADR 0025): null for roles that may not see them.
    costs_visible: bool
    cost_currency: str | None
    goods_cost: Decimal4 | None
    courier_cost: Decimal4 | None
    total_cost: Decimal4 | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class SampleConversion(BaseModel):
    sample: SampleRead
    quotation_id: uuid.UUID
    quotation_ref: str
