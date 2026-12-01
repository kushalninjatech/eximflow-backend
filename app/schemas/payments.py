"""Receivables, payments, matching suggestions, FX rates, collections, realisation and incentives.

Amounts are strings with 4 decimals (`Decimal4`); FX rates have 8. Reads for people without
`finance:read` carry `amounts_visible: false` and null amounts (ADR 0044).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.payment_constants import (
    AgeingBucket,
    AllocationMethod,
    FxRateSource,
    IncentiveStatus,
    InvoiceKind,
    InvoiceStatus,
    MatchKind,
    PaymentSource,
    PaymentStatus,
    RealisationStatus,
    ReminderTone,
)
from app.packs.base import BlockerAction, StageRecorder
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, StrictModel
from app.schemas.pagination import Page

_RATE_SCALE = Decimal("0.00000001")


def _rate8(value: Decimal) -> str:
    return format(value.quantize(_RATE_SCALE), "f")


Rate8 = Annotated[Decimal, PlainSerializer(_rate8, return_type=str, when_used="json")]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Ref120 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
Money = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
MoneyOrZero = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
RateIn = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=8)]
ConfidenceIn = Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)]
ProgrammeCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,47}$"),
]
StageCode = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,47}$")]
FactKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$")]


class CurrencyAmount(BaseModel):
    currency: str
    amount: Decimal4 | None
    count: int


class LabelledCode(BaseModel):
    code: str
    label: str


# ---------------------------------------------------------------- invoices


class InvoiceCreate(StrictModel):
    """Invoice a sales order. Amount defaults to what is left to invoice (commercial) or the
    advance (proforma); the due date to the issue date + payment terms."""

    sales_order_id: uuid.UUID
    kind: InvoiceKind = InvoiceKind.COMMERCIAL
    shipment_id: uuid.UUID | None = None
    amount: Money | None = None
    issue_date: date | None = None
    due_date: date | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=720)] | None = None
    buyer_reference: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None
    ) = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _dates(self) -> InvoiceCreate:
        if self.issue_date and self.due_date and self.due_date < self.issue_date:
            raise ValueError("The due date can't be before the issue date.")
        if self.due_date is not None and self.payment_terms_days is not None:
            raise ValueError("Give a due date or payment terms, not both.")
        return self


class PatternRead(BaseModel):
    kind: str
    label: str
    sample_size: int
    average_days_late: Decimal | None
    on_time_share: Decimal | None


class InvoiceRead(BaseModel):
    id: uuid.UUID
    ref: str
    kind: InvoiceKind
    status: InvoiceStatus
    status_label: str
    trade_direction: str
    sales_order_id: uuid.UUID | None
    shipment_id: uuid.UUID | None
    customer_id: uuid.UUID
    customer_name: str | None
    pi_number: str | None
    buyer_reference: str | None
    currency: str
    issue_date: date
    due_date: date
    payment_terms_days: int | None
    days_overdue: int
    bucket: AgeingBucket | None
    bucket_label: str | None
    amounts_visible: bool
    total_amount: Decimal4 | None
    settled_amount: Decimal4 | None
    outstanding_amount: Decimal4 | None
    settled_on: date | None
    created_at: datetime
    version: int


class AllocationRead(BaseModel):
    id: uuid.UUID
    payment_id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_ref: str | None
    currency: str
    amount: Decimal4
    invoice_currency: str | None
    invoice_amount: Decimal4
    bank_charges: Decimal4
    fx_rate: Rate8 | None
    fx_rate_date: date | None
    method: AllocationMethod
    confidence: Decimal | None
    created_at: datetime


class ReminderRead(BaseModel):
    id: uuid.UUID
    tone: ReminderTone
    tone_label: str
    days_overdue: int
    drafted_on: date
    approval_id: uuid.UUID | None
    approval_status: str | None


class InvoiceDetail(InvoiceRead):
    allocations: list[AllocationRead]
    reminders: list[ReminderRead]
    payment_pattern: PatternRead
    expected_payment_date: date | None


class InvoiceGroup(BaseModel):
    key: str
    label: str
    count: int
    # Outstanding per currency, never summed across currencies; empty without finance access.
    totals: list[CurrencyAmount]
    items: list[InvoiceRead]
    next_cursor: str | None = None
    payment_pattern: PatternRead | None = None


class InvoiceBoard(BaseModel):
    group_by: str
    groups: list[InvoiceGroup]


class ReminderOutcome(BaseModel):
    reminder: ReminderRead
    route: str
    approval_id: uuid.UUID


# ---------------------------------------------------------------- payments


class PaymentCreate(StrictModel):
    amount: Money
    currency: CurrencyCode
    value_date: date
    payer_party_id: uuid.UUID | None = None
    payer_name: Name | None = None
    remitter_text: LongText | None = None
    bank_reference: Ref120 | None = None
    bank_charges: MoneyOrZero | None = None
    converted_amount: Money | None = None
    converted_currency: CurrencyCode | None = None
    fx_rate: RateIn | None = None
    fx_rate_date: date | None = None
    source: PaymentSource = PaymentSource.MANUAL
    source_document_id: uuid.UUID | None = None
    # Our account it landed in; default: the default account of `currency` (ADR 0078).
    bank_account_id: uuid.UUID | None = None

    @field_validator("source")
    @classmethod
    def _source(cls, value: PaymentSource) -> PaymentSource:
        if value is PaymentSource.STATEMENT_LINE:
            raise ValueError("Statement lines come from POST /payments/statements.")
        return value


class PaymentRead(BaseModel):
    id: uuid.UUID
    amount: Decimal4
    currency: str
    value_date: date
    payer_party_id: uuid.UUID | None
    payer_name: str | None
    remitter_text: str | None
    bank_reference: str | None
    bank_charges: Decimal4 | None
    converted_amount: Decimal4 | None
    converted_currency: str | None
    fx_rate: Rate8 | None
    fx_rate_date: date | None
    source: PaymentSource
    source_document_id: uuid.UUID | None
    allocated_amount: Decimal4
    unallocated_amount: Decimal4
    status: PaymentStatus
    status_label: str
    created_at: datetime
    version: int
    bank_account_id: uuid.UUID | None = None


class PaymentDetail(PaymentRead):
    allocations: list[AllocationRead]


class SuggestionLineRead(BaseModel):
    invoice_id: uuid.UUID
    invoice_ref: str
    invoice_currency: str
    amount: Decimal4
    invoice_amount: Decimal4
    bank_charges: Decimal4
    fx_rate: Rate8 | None
    fx_rate_date: date | None
    fx_rate_id: uuid.UUID | None


class SuggestionRead(BaseModel):
    kind: MatchKind
    kind_label: str
    confidence: Decimal
    reasons: list[LabelledCode]
    warnings: list[LabelledCode]
    lines: list[SuggestionLineRead]
    unallocated: Decimal4
    allocatable: bool
    # Would be applied without a person under the tenant's settings (shown, never assumed).
    auto_apply_eligible: bool


class SuggestionList(BaseModel):
    payment: PaymentRead
    suggestions: list[SuggestionRead]
    label: str


class AllocateLine(StrictModel):
    invoice_id: uuid.UUID
    # From the payment, in the payment currency.
    amount: Money
    # Shortfall accepted as bank charges, in the invoice currency.
    bank_charges: MoneyOrZero = Decimal(0)
    # Required when the invoice is in another currency than the payment.
    fx_rate_id: uuid.UUID | None = None


class AllocateRequest(StrictModel):
    lines: Annotated[list[AllocateLine], Field(min_length=1, max_length=10)]
    # The confidence of the suggestion the person confirmed, kept for learning.
    confidence: ConfidenceIn | None = None

    @model_validator(mode="after")
    def _distinct(self) -> AllocateRequest:
        ids = [line.invoice_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("Each invoice can appear once.")
        return self


class AllocateResult(BaseModel):
    payment: PaymentDetail
    invoices: list[InvoiceRead]
    realisation_ids: list[uuid.UUID]


class StatementIssueRead(BaseModel):
    line_no: int
    code: str
    detail: str


class StatementImportResult(BaseModel):
    format: str
    account: str | None
    created: list[PaymentRead]
    skipped_duplicates: int
    skipped_debits: int
    issues: list[StatementIssueRead]


class PaymentSettingsRead(BaseModel):
    auto_apply_max_amount: Decimal4 | None
    auto_apply_currency: str | None
    auto_apply_min_confidence: Decimal
    charges_tolerance_pct: Decimal
    charges_caps: dict[str, Decimal4]
    reminders_enabled: bool
    reminder_min_gap_days: int
    version: int


class PaymentSettingsUpdate(StrictModel):
    auto_apply_max_amount: MoneyOrZero | None = None
    auto_apply_currency: CurrencyCode | None = None
    auto_apply_min_confidence: Annotated[Decimal, Field(ge=Decimal("0.5"), le=1)] = Decimal("0.95")
    charges_tolerance_pct: Annotated[DecimalIn, Field(ge=0, le=20, decimal_places=2)] = Decimal(5)
    # None keeps the built-in caps per currency.
    charges_caps: dict[CurrencyCode, MoneyOrZero] | None = None
    reminders_enabled: bool = True
    reminder_min_gap_days: Annotated[int, Field(ge=1, le=60)] = 7

    @model_validator(mode="after")
    def _pair(self) -> PaymentSettingsUpdate:
        if (self.auto_apply_max_amount is None) != (self.auto_apply_currency is None):
            raise ValueError("Give the auto-apply limit and its currency together.")
        return self


# ---------------------------------------------------------------- FX rates


class FxRateCreate(StrictModel):
    base: CurrencyCode
    quote: CurrencyCode
    rate_date: date
    rate: RateIn
    source: FxRateSource = FxRateSource.MANUAL


class FxRateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    base: str
    quote: str
    rate_date: date
    rate: Rate8
    source: FxRateSource
    created_at: datetime


# ---------------------------------------------------------------- summary


class BucketTotal(BaseModel):
    bucket: AgeingBucket
    label: str
    currency: str
    amount: Decimal4 | None
    count: int


class PaymentsSummary(BaseModel):
    amounts_visible: bool
    # Everything still to be received on open invoices, per currency.
    money_in_motion: list[CurrencyAmount]
    overdue: list[CurrencyAmount]
    ageing: list[BucketTotal]
    unallocated_payments: list[CurrencyAmount]
    incentives_due: list[CurrencyAmount]
    incentives_blocked: int
    realisation_open: int
    reminders_waiting: int


# ---------------------------------------------------------------- realisation


class StageRead(BaseModel):
    code: str
    name: str
    recorded_by: StageRecorder
    reference_label: str | None
    done: bool
    occurred_on: date | None
    reference: str | None


class RealisationRead(BaseModel):
    id: uuid.UUID
    pack_code: str
    scheme: str | None
    invoice_id: uuid.UUID
    invoice_ref: str | None
    payment_id: uuid.UUID
    shipment_id: uuid.UUID | None
    currency: str
    amounts_visible: bool
    amount: Decimal4 | None
    realised_on: date
    current_stage: str
    current_stage_label: str
    next_stage: str | None
    status: RealisationStatus
    status_label: str
    stages: list[StageRead]
    deadline: date | None
    deadline_passed: bool
    declaration_ref: str | None
    declaration_date: date | None
    filing_name: str | None
    # Drafted data for a person to file; EximFlow never files it.
    filing_draft: dict[str, str | None] | None
    version: int


class StageRecord(StrictModel):
    stage: StageCode
    reference: Ref120 | None = None
    occurred_on: date | None = None
    declaration_ref: Ref | None = None
    declaration_date: date | None = None


# ---------------------------------------------------------------- incentives

Facts = Annotated[dict[FactKey, JsonValue], Field(max_length=30)]


def _scalar_facts(value: dict[str, JsonValue] | None) -> dict[str, JsonValue] | None:
    if value is None:
        return None
    for key, fact in value.items():
        if isinstance(fact, dict | list):
            raise ValueError(f"Declaration fact {key} must be a single value.")
        if isinstance(fact, float):
            raise ValueError(f'Send {key} as a string, like "1250.50", so it stays exact.')
        if isinstance(fact, str) and len(fact) > 200:
            raise ValueError(f"Declaration fact {key} is too long.")
    return value


class _IncentiveAmounts(StrictModel):
    currency: CurrencyCode | None = None
    expected_amount: MoneyOrZero | None = None
    claimed_amount: MoneyOrZero | None = None
    received_amount: MoneyOrZero | None = None

    @model_validator(mode="after")
    def _currency(self) -> _IncentiveAmounts:
        amounts = (self.expected_amount, self.claimed_amount, self.received_amount)
        if self.currency is None and any(a is not None for a in amounts):
            raise ValueError("Give a currency with the amounts.")
        return self


class IncentiveCreate(_IncentiveAmounts):
    shipment_id: uuid.UUID
    programme_code: ProgrammeCode
    invoice_id: uuid.UUID | None = None
    declaration_ref: Ref | None = None
    declaration_date: date | None = None
    declaration_data: Facts = Field(default_factory=dict)
    claim_deadline: date | None = None
    broker_party_id: uuid.UUID | None = None
    notes: Notes | None = None

    _facts = field_validator("declaration_data")(_scalar_facts)


class IncentiveUpdate(StrictModel):
    """Only the fields sent change (PATCH)."""

    invoice_id: uuid.UUID | None = None
    declaration_ref: Ref | None = None
    declaration_date: date | None = None
    declaration_data: Facts | None = None
    currency: CurrencyCode | None = None
    expected_amount: MoneyOrZero | None = None
    claimed_amount: MoneyOrZero | None = None
    received_amount: MoneyOrZero | None = None
    status: IncentiveStatus | None = None
    claim_deadline: date | None = None
    scrip_ref: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = (
        None
    )
    broker_party_id: uuid.UUID | None = None
    notes: Notes | None = None

    _facts = field_validator("declaration_data")(_scalar_facts)


class BlockerRead(BaseModel):
    code: str
    message: str
    action: BlockerAction


class IncentiveRead(BaseModel):
    id: uuid.UUID
    pack_code: str
    programme_code: str
    programme_name: str
    shipment_id: uuid.UUID
    invoice_id: uuid.UUID | None
    declaration_ref: str | None
    declaration_date: date | None
    declaration_data: dict[str, JsonValue]
    declaration_fields: list[str]
    currency: str | None
    amounts_visible: bool
    expected_amount: Decimal4 | None
    claimed_amount: Decimal4 | None
    received_amount: Decimal4 | None
    status: IncentiveStatus
    status_label: str
    blockers: list[BlockerRead]
    claim_deadline: date | None
    scrip_ref: str | None
    broker_party_id: uuid.UUID | None
    amendment_approval_id: uuid.UUID | None
    notes: str | None
    created_at: datetime
    version: int


InvoicePage = Page[InvoiceRead]
PaymentPage = Page[PaymentRead]
RealisationPage = Page[RealisationRead]
IncentivePage = Page[IncentiveRead]
FxRatePage = Page[FxRateRead]
