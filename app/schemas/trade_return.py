"""Returns and re-imports (RET-01, RET-02; ADR 0413). Quantities and amounts are strings on the wire
(never JSON floats); a quantity always carries its unit.

`ReimportOfRead` is also the `reimport_of` block of a shipment read, so this module imports nothing
from `schemas/shipment.py`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from app.core.order_constants import ReturnReason, ReturnResolution, ReturnStatus
from app.schemas.common import Decimal4, DecimalIn, StrictModel, UnitCode
from app.schemas.money import Notes, Reason

Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]


class ReturnLineIn(StrictModel):
    """One returned line: the shipment line (or, once invoices carry lines, the invoice line) it
    comes from, how much in which unit, and why."""

    shipment_line_id: uuid.UUID | None = None
    invoice_line_id: uuid.UUID | None = None
    quantity: Quantity
    unit: UnitCode
    reason: ReturnReason
    note: Notes | None = None

    @model_validator(mode="after")
    def _one_source(self) -> ReturnLineIn:
        if (self.shipment_line_id is None) == (self.invoice_line_id is None):
            raise ValueError("Give either the shipment line or the invoice line, not both.")
        return self


ReturnLines = Annotated[list[ReturnLineIn], Field(min_length=1, max_length=200)]


class ReturnCreate(StrictModel):
    buyer_id: uuid.UUID
    shipment_id: uuid.UUID
    invoice_id: uuid.UUID | None = None
    lines: ReturnLines
    resolution: ReturnResolution
    physical_return: bool = False


class ReturnUpdate(StrictModel):
    """An open return's terms; only what is sent changes. `lines` replaces the whole set."""

    invoice_id: uuid.UUID | None = None
    lines: ReturnLines | None = None
    resolution: ReturnResolution | None = None
    physical_return: bool | None = None


class ReturnTransition(StrictModel):
    to: Literal[
        ReturnStatus.IN_TRANSIT, ReturnStatus.RECEIVED, ReturnStatus.CLOSED, ReturnStatus.CANCELLED
    ]
    reason: Reason | None = None


class ReturnLineRead(BaseModel):
    id: uuid.UUID
    shipment_line_id: uuid.UUID | None
    invoice_line_id: uuid.UUID | None
    line_no: int | None
    product_id: uuid.UUID
    product_name: str | None
    description: str | None
    quantity: Decimal4
    unit: str
    reason: ReturnReason
    reason_label: str
    note: str | None
    # The returned share of the shipment line's value (null when the line has none).
    value: Decimal4 | None
    currency: str | None


class ReturnTotals(BaseModel):
    value: Decimal4 | None
    currency: str | None


class ReturnRead(BaseModel):
    id: uuid.UUID
    ref: str
    buyer_id: uuid.UUID
    buyer_name: str | None
    shipment_id: uuid.UUID
    shipment_ref: str | None
    invoice_id: uuid.UUID | None
    invoice_number: str | None
    lines: list[ReturnLineRead]
    resolution: ReturnResolution
    resolution_label: str
    physical_return: bool
    status: ReturnStatus
    status_reason: str | None
    invoice_note_id: uuid.UUID | None
    credit_note_number: str | None
    reimport_shipment_id: uuid.UUID | None
    reimport_shipment_ref: str | None
    totals: ReturnTotals
    # What a person does next that the system doesn't do (a replacement order, a repair).
    next_step: str | None
    entity_id: uuid.UUID
    created_at: datetime
    version: int


class ReimportShipmentRead(BaseModel):
    shipment_id: uuid.UUID
    ref: str


class ReimportReliefRead(BaseModel):
    """The relief the importing country's pack states for returned goods (ADR 0413)."""

    code: str
    name: str
    declaration_type: str | None = None
    within_months: int | None = None
    conditions: list[str] = []
    sources: list[str] = []


class ReimportOfRead(BaseModel):
    """On a re-import shipment: the export the goods went out on, for the import declaration and
    the pack's relief claim."""

    return_id: uuid.UUID
    return_ref: str
    shipment_id: uuid.UUID
    shipment_ref: str
    export_country: str | None = None
    export_declaration_id: uuid.UUID | None = None
    export_declaration_number: str | None = None
    export_declaration_date: date | None = None
    invoice_id: uuid.UUID | None = None
    invoice_number: str | None = None
    relief: ReimportReliefRead | None = None
