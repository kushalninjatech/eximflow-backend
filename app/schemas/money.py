"""Advances, payments out, realised FX, statements of account and the owner dashboard
(ADR 0121-0123).

Amounts are strings with 4 decimals (`Decimal4`); rates have 8. Reads for people without
`finance:read` carry `amounts_visible: false` and null amounts (ADR 0044). This module depends on
nothing in `schemas/payments.py` (which imports from here); schemas that need invoice or
allocation reads live in `schemas/advances.py`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, PlainSerializer, StringConstraints, model_validator

from app.core.money_constants import (
    AdvanceStatus,
    FxRateBasis,
    OutgoingPaymentKind,
    OutgoingPaymentMethod,
    OutgoingPaymentStatus,
    OutgoingPaymentTransition,
    RealisedFxGroupBy,
    RealisedFxKind,
    RealisedFxStatus,
    StatementLineKind,
)
from app.core.payment_constants import FxRateSource
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, StrictModel

_RATE_SCALE = Decimal("0.00000001")


def _rate8(value: Decimal) -> str:
    return format(value.quantize(_RATE_SCALE), "f")


Rate8 = Annotated[Decimal, PlainSerializer(_rate8, return_type=str, when_used="json")]
Money = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
MoneyOrZero = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
RateIn = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=8)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Ref120 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
BillRef = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]


class CurrencyFigure(BaseModel):
    currency: str
    amount: Decimal4 | None
    count: int


class MoneyFigure(BaseModel):
    """A figure per currency (never summed across currencies) and in the base currency at the
    rates the response lists; `base` is null while a currency in it has no rate."""

    amounts: list[CurrencyFigure]
    base: Decimal4 | None
    missing_rates: list[str] = Field(default_factory=list)


class FxRateUsed(BaseModel):
    """1 `currency` = `rate` `base_currency`, and where that rate came from."""

    currency: str
    base_currency: str
    rate: Rate8
    rate_date: date
    basis: FxRateBasis
    basis_label: str
    source: FxRateSource | None = None
    fx_rate_id: uuid.UUID | None = None
    inverse: bool = False


class MissingRate(BaseModel):
    """Record this rate to complete a figure: 1 `currency` in `base_currency` on or before
    `on`."""

    currency: str
    base_currency: str
    on: date


# ---------------------------------------------------------------- advances (ADR 0121)


class AdvanceHold(StrictModel):
    """Hold part of a receipt as an advance for a sales order (optionally answering its
    proforma invoice)."""

    sales_order_id: uuid.UUID
    amount: Money
    proforma_invoice_id: uuid.UUID | None = None


class AdvanceRead(BaseModel):
    id: uuid.UUID
    payment_id: uuid.UUID
    sales_order_id: uuid.UUID
    sales_order_ref: str | None
    customer_id: uuid.UUID
    customer_name: str | None
    proforma_invoice_id: uuid.UUID | None
    proforma_ref: str | None
    currency: str
    received_on: date
    status: AdvanceStatus
    status_label: str
    amounts_visible: bool
    amount: Decimal4 | None
    applied_amount: Decimal4 | None
    remaining_amount: Decimal4 | None
    released_at: datetime | None
    release_reason: str | None
    created_at: datetime
    version: int


class AdvanceRelease(StrictModel):
    reason: Reason


# ---------------------------------------------------------------- realised FX (ADR 0123)


class RealisedFxLine(BaseModel):
    allocation_id: uuid.UUID
    payment_id: uuid.UUID
    # The receipt's bank reference, when it has one.
    payment_reference: str | None
    invoice_id: uuid.UUID
    invoice_ref: str | None
    customer_id: uuid.UUID
    shipment_id: uuid.UUID | None
    advance_id: uuid.UUID | None
    kind: RealisedFxKind
    kind_label: str
    # The receipt's value date: when the gain or loss is realised.
    realised_on: date
    invoice_currency: str
    invoice_amount: Decimal4
    bank_charges: Decimal4
    payment_currency: str
    amount: Decimal4
    base_currency: str
    booked_rate: FxRateUsed | None
    realised_rate: FxRateUsed | None
    booked_base: Decimal4 | None
    realised_base: Decimal4 | None
    # Positive: a gain; negative: a loss; null while a rate is missing.
    gain: Decimal4 | None
    status: RealisedFxStatus
    status_label: str
    missing: MissingRate | None = None


class RealisedFxTotals(BaseModel):
    base_currency: str
    # Net of gains and losses (computed lines only).
    net: Decimal4
    gains: Decimal4
    # As a positive number.
    losses: Decimal4
    count: int
    # Lines whose gain can't be computed until a rate is recorded.
    missing: int


class RealisedFx(BaseModel):
    """On an invoice or a receipt: its allocations' gain or loss."""

    base_currency: str
    totals: RealisedFxTotals
    lines: list[RealisedFxLine]


class RealisedFxGroup(BaseModel):
    key: str
    label: str
    totals: RealisedFxTotals
    # Forward-contract gain or loss on the receipts in this group (#240): a separate figure, never
    # part of `totals`. Receipts split over several groups share it pro rata to what they cover.
    forward_gain_loss: Decimal4 = Decimal(0)


class RealisedFxReport(BaseModel):
    base_currency: str
    time_zone: str
    date_from: date
    date_to: date
    group_by: RealisedFxGroupBy | None
    totals: RealisedFxTotals
    groups: list[RealisedFxGroup]
    rates: list[FxRateUsed]
    missing_rates: list[MissingRate]
    # Only with `lines=true`.
    lines: list[RealisedFxLine] = Field(default_factory=list)
    # Every forward gain or loss in the period (#240), in the base currency: utilisations on
    # receipts by the receipt's value date and those without a receipt by their own date,
    # whatever the allocations or filters; contracts quoted in another currency are left out.
    # The groups' figures are allocation-based and need not add up to it.
    forward_gain_loss: Decimal4 = Decimal(0)


# ---------------------------------------------------------------- statement (ADR 0121 §8)


class StatementLine(BaseModel):
    date: date
    kind: StatementLineKind
    label: str
    reference: str | None
    debit: Decimal4
    credit: Decimal4
    balance: Decimal4
    invoice_id: uuid.UUID | None = None
    payment_id: uuid.UUID | None = None
    advance_id: uuid.UUID | None = None
    note_id: uuid.UUID | None = None


class StatementCurrency(BaseModel):
    currency: str
    opening_balance: Decimal4
    debits: Decimal4
    credits: Decimal4
    # What the buyer owes in this currency (negative: money of theirs we hold).
    closing_balance: Decimal4
    lines: list[StatementLine]


class Statement(BaseModel):
    party_id: uuid.UUID
    party_name: str
    as_of: date
    time_zone: str
    date_from: date | None
    date_to: date
    currencies: list[StatementCurrency]


# ---------------------------------------------------------------- payments out (ADR 0122)


class OutgoingPaymentCreate(StrictModel):
    kind: OutgoingPaymentKind = OutgoingPaymentKind.PAYMENT
    payee_party_id: uuid.UUID
    purchase_order_id: uuid.UUID | None = None
    bill_reference: BillRef | None = None
    amount: Money
    currency: CurrencyCode
    payment_date: date
    method: OutgoingPaymentMethod = OutgoingPaymentMethod.BANK_TRANSFER
    bank_reference: Ref120 | None = None
    # Our account it left from (same currency, or the converted currency).
    bank_account_id: uuid.UUID | None = None
    bank_charges: MoneyOrZero | None = None
    converted_amount: Money | None = None
    converted_currency: CurrencyCode | None = None
    fx_rate: RateIn | None = None
    fx_rate_date: date | None = None
    notes: Notes | None = None
    # Record it at once (the money already left) instead of keeping a draft.
    record: bool = False
    # The supplier bill it pays (ADR 0372): recording settles the bill.
    vendor_bill_id: uuid.UUID | None = None


class OutgoingPaymentUpdate(StrictModel):
    """PATCH: only the fields sent change. A recorded payment takes notes and references only."""

    kind: OutgoingPaymentKind | None = None
    payee_party_id: uuid.UUID | None = None
    purchase_order_id: uuid.UUID | None = None
    bill_reference: BillRef | None = None
    amount: Money | None = None
    currency: CurrencyCode | None = None
    payment_date: date | None = None
    method: OutgoingPaymentMethod | None = None
    bank_reference: Ref120 | None = None
    bank_account_id: uuid.UUID | None = None
    bank_charges: MoneyOrZero | None = None
    converted_amount: Money | None = None
    converted_currency: CurrencyCode | None = None
    fx_rate: RateIn | None = None
    fx_rate_date: date | None = None
    notes: Notes | None = None
    # Only while the payment is a draft; null unlinks it (ADR 0372).
    vendor_bill_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _required(self) -> OutgoingPaymentUpdate:
        for name in _REQUIRED_ON_PAYMENT:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


_REQUIRED_ON_PAYMENT = ("kind", "payee_party_id", "amount", "currency", "payment_date", "method")


class OutgoingPaymentTransitionRequest(StrictModel):
    to: OutgoingPaymentTransition
    reason: Reason | None = None

    @model_validator(mode="after")
    def _reason(self) -> OutgoingPaymentTransitionRequest:
        if self.to is OutgoingPaymentTransition.CANCELLED and self.reason is None:
            raise ValueError("Give a reason for cancelling.")
        return self


class OutgoingPaymentRead(BaseModel):
    id: uuid.UUID
    ref: str
    kind: OutgoingPaymentKind
    kind_label: str
    status: OutgoingPaymentStatus
    status_label: str
    payee_party_id: uuid.UUID
    payee_name: str | None
    purchase_order_id: uuid.UUID | None
    purchase_order_ref: str | None
    bill_reference: str | None
    amount: Decimal4
    currency: str
    payment_date: date
    method: OutgoingPaymentMethod
    method_label: str
    bank_reference: str | None
    bank_account_id: uuid.UUID | None
    bank_charges: Decimal4 | None
    converted_amount: Decimal4 | None
    converted_currency: str | None
    fx_rate: Rate8 | None
    fx_rate_date: date | None
    notes: str | None
    recorded_at: datetime | None
    recorded_by: uuid.UUID | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    version: int
    # The supplier bill it pays and that bill's number from the supplier (ADR 0372).
    vendor_bill_id: uuid.UUID | None
    vendor_bill_number: str | None
