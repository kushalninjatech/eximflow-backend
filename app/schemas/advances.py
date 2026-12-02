"""Applying advances to invoices and an order's money (ADR 0121): the reads that carry invoices and
allocations."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import Decimal4, StrictModel
from app.schemas.money import AdvanceRead, Money, MoneyOrZero
from app.schemas.payments import AllocationRead, InvoiceRead


class AdvanceDetail(AdvanceRead):
    # Allocations drawn from it; amounts in the advance's currency (`currency` of each line).
    applications: list[AllocationRead] = Field(default_factory=list)
    reversed_applications: list[AllocationRead] = Field(default_factory=list)


class AdvanceApplyLine(StrictModel):
    invoice_id: uuid.UUID
    # From the advance, in the advance's currency.
    amount: Money
    # Shortfall accepted as bank charges, in the invoice currency.
    bank_charges: MoneyOrZero = Decimal(0)
    # When the invoice is in another currency than the advance: the rate to use.
    fx_rate_id: uuid.UUID | None = None


class AdvanceApply(StrictModel):
    lines: Annotated[list[AdvanceApplyLine], Field(min_length=1, max_length=10)]

    @model_validator(mode="after")
    def _distinct(self) -> AdvanceApply:
        ids = [line.invoice_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("Each invoice can appear once.")
        return self


class AdvanceApplyResult(BaseModel):
    advance: AdvanceDetail
    invoices: list[InvoiceRead]
    realisation_ids: list[uuid.UUID]


class AdvanceTotalRead(BaseModel):
    currency: str
    received: Decimal4 | None
    applied: Decimal4 | None
    remaining: Decimal4 | None
    count: int


class ReceivableRead(BaseModel):
    """What the order's commercial invoices still owe in one currency, and net of the advances
    held in that currency."""

    currency: str
    outstanding: Decimal4 | None
    advances_remaining: Decimal4 | None
    net: Decimal4 | None


class LinkedLcRead(BaseModel):
    id: uuid.UUID
    lc_number: str
    status: str


class OrderMoney(BaseModel):
    """The money of one sales order (SO-02f)."""

    sales_order_id: uuid.UUID
    ref: str
    status: str
    customer_id: uuid.UUID
    customer_name: str | None
    currency: str
    amounts_visible: bool
    order_total: Decimal4 | None
    # The advance the order's terms ask for.
    advance_requested: Decimal4 | None
    # Issued commercial invoices (drafts and cancelled ones not).
    invoiced: Decimal4 | None
    to_invoice: Decimal4 | None
    proformas: list[InvoiceRead]
    invoices: list[InvoiceRead]
    advances: list[AdvanceRead]
    advance_totals: list[AdvanceTotalRead]
    receivable: list[ReceivableRead]
    letters_of_credit: list[LinkedLcRead]
