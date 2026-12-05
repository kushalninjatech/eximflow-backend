"""Job work and subcontracting (BM-74, JW-01/JW-02, ADR 0414). Quantities and amounts are strings on
the wire (never JSON floats); a quantity always carries its unit."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.core.order_constants import (
    JobWorkBalanceResult,
    JobWorkChargeBasis,
    JobWorkGoodsClass,
    JobWorkLineKind,
    JobWorkStatus,
)
from app.schemas.common import Decimal4, DecimalIn, StrictModel, UnitCode
from app.schemas.money import Notes, Reason

Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Loss = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Percent = Annotated[DecimalIn, Field(ge=0, le=100, max_digits=9, decimal_places=4)]
ChargeAmount = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
# Checked against ISO 4217 by the service (422 `currency_invalid`).
CurrencyIn = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=8)]
Process = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
DocRef = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Batch = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


# ---------------------------------------------------------------- writes


class JobWorkOrderCreate(StrictModel):
    job_worker_id: uuid.UUID
    process: Process
    sales_order_id: uuid.UUID | None = None
    output_product_id: uuid.UUID
    output_quantity: Quantity
    output_unit: UnitCode
    allowed_loss_pct: Percent = Decimal(0)
    charge_amount: ChargeAmount | None = None
    charge_basis: JobWorkChargeBasis | None = None
    currency: CurrencyIn | None = None
    due_on: date | None = None


class JobWorkOrderUpdate(StrictModel):
    """A draft order's terms; only what is sent changes."""

    job_worker_id: uuid.UUID | None = None
    process: Process | None = None
    sales_order_id: uuid.UUID | None = None
    output_product_id: uuid.UUID | None = None
    output_quantity: Quantity | None = None
    output_unit: UnitCode | None = None
    allowed_loss_pct: Percent | None = None
    charge_amount: ChargeAmount | None = None
    charge_basis: JobWorkChargeBasis | None = None
    currency: CurrencyIn | None = None
    due_on: date | None = None


class JobWorkIssueCreate(StrictModel):
    """Material sent to the job worker: from a lot (stock leaves it) or not tracked in stock."""

    product_id: uuid.UUID
    lot_id: uuid.UUID | None = None
    quantity: Quantity
    unit: UnitCode
    issued_on: date
    dispatch_ref: DocRef | None = None
    goods_class: JobWorkGoodsClass = JobWorkGoodsClass.INPUT


class JobWorkConsumptionIn(StrictModel):
    """How much of one issue a receipt line settles, and the process loss (same unit)."""

    issue_id: uuid.UUID
    quantity: Quantity
    unit: UnitCode
    loss_quantity: Loss | None = None


class JobWorkReceiptLineIn(StrictModel):
    kind: JobWorkLineKind
    product_id: uuid.UUID
    quantity: Quantity
    unit: UnitCode
    batch_number: Batch | None = None
    consumptions: Annotated[list[JobWorkConsumptionIn], Field(min_length=1, max_length=50)]


class JobWorkReceiptCreate(StrictModel):
    received_on: date
    # The job worker's return document and its date.
    return_ref: DocRef | None = None
    return_date: date | None = None
    # Where the lots go; defaults to the warehouse the material was sent from.
    location_id: uuid.UUID | None = None
    notes: Notes | None = None
    lines: Annotated[list[JobWorkReceiptLineIn], Field(min_length=1, max_length=100)]


class JobWorkTransition(StrictModel):
    to: Literal[
        JobWorkStatus.ISSUED,
        JobWorkStatus.IN_PROCESS,
        JobWorkStatus.COMPLETED,
        JobWorkStatus.CANCELLED,
    ]
    reason: Reason | None = None


class JobWorkBillLink(StrictModel):
    vendor_bill_id: uuid.UUID


# ---------------------------------------------------------------- reads


class JobWorkIssueRead(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str | None
    lot_id: uuid.UUID | None
    lot_ref: str | None
    quantity: Decimal4
    unit: str
    # What left the lot, in its unit.
    lot_quantity: Decimal4 | None
    lot_unit: str | None
    goods_class: JobWorkGoodsClass
    goods_class_label: str
    issued_on: date
    dispatch_ref: str | None
    due_back_on: date | None
    # In the issue's unit: settled into output, scrapped, returned, lost, still at the job worker.
    consumed_quantity: Decimal4
    scrap_quantity: Decimal4
    returned_quantity: Decimal4
    loss_quantity: Decimal4
    open_quantity: Decimal4
    created_at: datetime


class JobWorkConsumptionRead(BaseModel):
    id: uuid.UUID
    issue_id: uuid.UUID
    quantity: Decimal4
    unit: str
    loss_quantity: Decimal4
    issue_quantity: Decimal4
    issue_loss: Decimal4


class JobWorkReceiptLineRead(BaseModel):
    id: uuid.UUID
    line_no: int
    kind: JobWorkLineKind
    kind_label: str
    product_id: uuid.UUID
    product_name: str | None
    quantity: Decimal4
    unit: str
    batch_number: str | None
    lot_id: uuid.UUID | None
    lot_ref: str | None
    # Null for people who can't see costs (`costs_visible` on the order).
    unit_cost: Decimal4 | None
    cost_currency: str | None
    cost_incomplete: bool
    consumptions: list[JobWorkConsumptionRead]


class JobWorkReceiptRead(BaseModel):
    id: uuid.UUID
    received_on: date
    return_ref: str | None
    return_date: date | None
    location_id: uuid.UUID | None
    notes: str | None
    lines: list[JobWorkReceiptLineRead]
    created_at: datetime


class JobWorkMaterialBalance(BaseModel):
    """One material sent (a product in one unit): where it went."""

    product_id: uuid.UUID
    product_name: str | None
    unit: str
    sent: Decimal4
    consumed: Decimal4
    scrap: Decimal4
    returned: Decimal4
    loss: Decimal4
    open: Decimal4
    loss_pct: Decimal4
    result: JobWorkBalanceResult


class JobWorkBalance(BaseModel):
    """The material balance. Totals are given when every material is counted in one unit; else
    they are null and each material stands on its own (`materials`)."""

    unit: str | None
    sent: Decimal4 | None
    consumed: Decimal4 | None
    scrap: Decimal4 | None
    returned: Decimal4 | None
    loss: Decimal4 | None
    open: Decimal4 | None
    loss_pct: Decimal4 | None
    allowed_loss_pct: Decimal4
    result: JobWorkBalanceResult
    message: str | None
    # Processed goods received so far, in the order's output unit.
    received_output: Decimal4
    expected_output: Decimal4
    output_unit: str
    materials: list[JobWorkMaterialBalance]


class JobWorkBillRead(BaseModel):
    id: uuid.UUID
    ref: str
    supplier_bill_number: str
    status: str
    total_amount: Decimal4
    currency: str


class JobWorkOrderRead(BaseModel):
    id: uuid.UUID
    ref: str
    status: JobWorkStatus
    status_label: str
    status_reason: str | None
    allowed_transitions: list[JobWorkStatus]
    job_worker_id: uuid.UUID
    job_worker_name: str | None
    process: str
    sales_order_id: uuid.UUID | None
    sales_order_ref: str | None
    output_product_id: uuid.UUID
    output_product_name: str | None
    output_quantity: Decimal4
    output_unit: str
    allowed_loss_pct: Decimal4
    costs_visible: bool
    charge_amount: Decimal4 | None
    charge_basis: JobWorkChargeBasis | None
    currency: str | None
    due_on: date | None
    issues: list[JobWorkIssueRead]
    receipts: list[JobWorkReceiptRead]
    balance: JobWorkBalance
    vendor_bill_ids: list[uuid.UUID]
    # The linked bills' headers, for people with finance access (else empty).
    bills: list[JobWorkBillRead]
    # Document types the home country's pack needs for material sent on job work.
    required_documents: list[str]
    entity_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    version: int
