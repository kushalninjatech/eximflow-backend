"""Receivables, payments, matching suggestions, FX rates, collections, realisation and incentives.

Amounts are strings with 4 decimals (`Decimal4`); FX rates have 8. Reads for people without
`finance:read` carry `amounts_visible: false` and null amounts (ADR 0044).
"""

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
    JsonValue,
    PlainSerializer,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.payment_constants import (
    AgeingBucket,
    AllocationMethod,
    CertificateMatch,
    CertificateSource,
    CertificateStatus,
    FxRateSource,
    IncentiveStatus,
    InvoiceKind,
    InvoiceNoteKind,
    InvoiceNoteStatus,
    InvoiceStatus,
    InvoiceTransition,
    MatchKind,
    PaymentSource,
    PaymentStatus,
    RealisationStatus,
    ReminderState,
    ReminderTone,
    RemittanceStatus,
)
from app.packs.base import BlockerAction, StageRecorder
from app.schemas.common import CurrencyCode, Decimal4, DecimalIn, StrictModel
from app.schemas.invoice_tax import TaxTreatmentSnapshot, TreatmentCode  # --- #53 (field types)
from app.schemas.money import AdvanceRead, FxRateUsed, RealisedFx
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
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Money = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
MoneyOrZero = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
RateIn = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=8)]
ConfidenceIn = Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)]
ProgrammeCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,47}$"),
]
ClaimTypeCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$"),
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
    # A draft has no number and isn't a receivable until finalised (ADR 0102).
    draft: bool = False
    # --- #53 invoice tax treatment (ADR 0281): a code of the seller pack; absent = the default.
    tax_treatment_code: TreatmentCode | None = None

    @model_validator(mode="after")
    def _dates(self) -> InvoiceCreate:
        if self.issue_date and self.due_date and self.due_date < self.issue_date:
            raise ValueError("The due date can't be before the issue date.")
        if self.due_date is not None and self.payment_terms_days is not None:
            raise ValueError("Give a due date or payment terms, not both.")
        return self


class InvoiceOpening(StrictModel):
    """An invoice issued before the workspace started (an open-balance import, ADR 0114 §2): its
    own number, dates and total, and what is still outstanding (the rest was settled before)."""

    ref: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    customer_id: uuid.UUID
    trade_direction: TradeDirection = TradeDirection.EXPORT
    currency: CurrencyCode
    issue_date: date
    due_date: date | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=720)] | None = None
    total_amount: Money
    outstanding_amount: MoneyOrZero
    sales_order_id: uuid.UUID | None = None
    shipment_id: uuid.UUID | None = None
    buyer_reference: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None
    ) = None
    notes: Notes | None = None

    @model_validator(mode="after")
    def _consistent(self) -> InvoiceOpening:
        if self.due_date is not None and self.due_date < self.issue_date:
            raise ValueError("The due date can't be before the issue date.")
        if self.due_date is not None and self.payment_terms_days is not None:
            raise ValueError("Give a due date or payment terms, not both.")
        if self.outstanding_amount > self.total_amount:
            raise ValueError("The outstanding amount can't be more than the invoice amount.")
        return self


class InvoiceUpdate(StrictModel):
    """Edit a draft (PATCH: only the fields sent change). An issued invoice is locked."""

    shipment_id: uuid.UUID | None = None
    amount: Money | None = None
    issue_date: date | None = None
    due_date: date | None = None
    payment_terms_days: Annotated[int, Field(ge=0, le=720)] | None = None
    buyer_reference: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None
    ) = None
    notes: Notes | None = None
    # --- #53 invoice tax treatment (ADR 0281): drafts only; null clears it.
    tax_treatment_code: TreatmentCode | None = None
    # --- #650: the declaration amendment that allows editing a declaration-locked draft.
    declaration_amendment_event_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _terms(self) -> InvoiceUpdate:
        if self.due_date is not None and self.payment_terms_days is not None:
            raise ValueError("Give a due date or payment terms, not both.")
        return self


class InvoiceFinalize(StrictModel):
    """Number and lock a draft. `issue_date` replaces the drafted one (the due date follows
    when it was computed from payment terms)."""

    issue_date: date | None = None
    # --- #650: needed only when a declaration-locked draft gets a new issue date.
    declaration_amendment_event_id: uuid.UUID | None = None


class InvoiceTransitionRequest(StrictModel):
    to: InvoiceTransition
    reason: Reason


class InvoiceNoteCreate(StrictModel):
    kind: InvoiceNoteKind
    amount: Money
    reason: Reason
    tax_amount: MoneyOrZero | None = None
    note_date: date | None = None

    @model_validator(mode="after")
    def _tax(self) -> InvoiceNoteCreate:
        if self.tax_amount is not None and self.tax_amount > self.amount:
            raise ValueError("The tax part can't be more than the note's amount.")
        return self


class InvoiceNoteUpdate(StrictModel):
    """Change an issued note (the invoice moves by the difference) or cancel it."""

    amount: Money | None = None
    tax_amount: MoneyOrZero | None = None
    reason: Reason | None = None
    note_date: date | None = None
    status: InvoiceNoteStatus | None = None
    cancel_reason: Reason | None = None

    @model_validator(mode="after")
    def _cancel(self) -> InvoiceNoteUpdate:
        if self.status is InvoiceNoteStatus.CANCELLED and self.cancel_reason is None:
            raise ValueError("Give a reason for cancelling the note.")
        if self.cancel_reason is not None and self.status is not InvoiceNoteStatus.CANCELLED:
            raise ValueError("A cancel reason goes with status cancelled.")
        if self.status is InvoiceNoteStatus.ISSUED:
            raise ValueError("A note is issued when it is created; it can only be cancelled.")
        return self


class InvoiceNoteRead(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    kind: InvoiceNoteKind
    kind_label: str
    ref: str
    status: InvoiceNoteStatus
    status_label: str
    note_date: date
    currency: str
    amount: Decimal4
    tax_amount: Decimal4 | None
    reason: str
    cancel_reason: str | None
    cancelled_at: datetime | None
    created_at: datetime
    version: int


class PatternRead(BaseModel):
    kind: str
    label: str
    sample_size: int
    average_days_late: Decimal | None
    on_time_share: Decimal | None


class InvoiceRead(BaseModel):
    id: uuid.UUID
    # Null while a draft: the number is taken when it is finalised.
    ref: str | None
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
    # Credit and debit notes (ADR 0102): total + debited - credited is what the buyer owes.
    credited_amount: Decimal4 | None = None
    debited_amount: Decimal4 | None = None
    adjusted_total: Decimal4 | None = None
    finalized_at: datetime | None = None
    cancel_reason: str | None = None
    # --- #53 invoice tax treatment and e-invoice reference (ADR 0281)
    tax_treatment_code: str | None = None
    tax_treatment: TaxTreatmentSnapshot | None = None
    e_invoice_scheme: str | None = None
    e_invoice_reference: str | None = None
    e_invoice_qr: str | None = None
    e_invoice_recorded_at: datetime | None = None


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
    # Undone (ADR 0102): kept for the record; it no longer settles anything.
    reversed_at: datetime | None = None
    reversed_by: uuid.UUID | None = None
    reversal_reason: str | None = None
    # Drawn from an advance held for the order (ADR 0121).
    advance_id: uuid.UUID | None = None


class ReminderRead(BaseModel):
    id: uuid.UUID
    tone: ReminderTone
    tone_label: str
    days_overdue: int
    drafted_on: date
    approval_id: uuid.UUID | None
    approval_status: str | None


class DeclarationLockRead(BaseModel):
    """The filed export declaration that locks this invoice (#650, ADR 0102)."""

    declaration_id: uuid.UUID
    number: str | None
    type_code: str
    status: CustomsDeclarationStatus
    href: str  # the shipment's customs screen


class InvoiceDetail(InvoiceRead):
    allocations: list[AllocationRead]
    reminders: list[ReminderRead]
    payment_pattern: PatternRead
    expected_payment_date: date | None
    reversed_allocations: list[AllocationRead] = Field(default_factory=list)
    # Credit and debit notes, oldest first (also `GET /invoices/{id}/notes`).
    adjustments: list[InvoiceNoteRead] = Field(default_factory=list)
    # The rate it was booked at in the base currency, and the gain or loss its settlements
    # realised (ADR 0123); null without finance access.
    booked_rate: FxRateUsed | None = None
    realised_fx: RealisedFx | None = None
    # --- #650: set while a filed export declaration locks this export commercial invoice.
    declaration_lock: DeclarationLockRead | None = None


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
    # Hold the whole receipt as an advance for this order, optionally answering its proforma
    # invoice (ADR 0121).
    sales_order_id: uuid.UUID | None = None
    proforma_invoice_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _advance(self) -> PaymentCreate:
        if self.proforma_invoice_id is not None and self.sales_order_id is None:
            raise ValueError("A proforma invoice goes with its sales order (sales_order_id).")
        return self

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


# --- #240 forward utilisation
def _rate6(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.000001")), "f")


class ForwardUtilisationRead(BaseModel):
    """Part of a forward contract used by this receipt (ADR 0373)."""

    fx_contract_id: uuid.UUID
    # The contract's reference (FWD/...).
    ref: str
    # In the receipt's currency (the contract's base).
    amount: Decimal4
    # The spot rate recorded for the utilisation (quote per 1 unit of the receipt's currency).
    rate: Annotated[Decimal, PlainSerializer(_rate6, return_type=str, when_used="json")]
    # The contract's quote currency (ISO 4217); `gain_loss` is in it.
    quote: str
    # In the contract's quote currency; positive is a gain.
    gain_loss: Decimal4


# --- #910 scrip-sale uses
class ScripSaleUseRead(BaseModel):
    """Money from this receipt recorded against a scrip sale (#868)."""

    # scrip_sale_receipts.id
    receipt_id: uuid.UUID
    scrip_id: uuid.UUID
    scrip_number: str
    programme_code: str
    scrip_archived: bool
    # The sale (a transfer movement).
    movement_id: uuid.UUID
    # The buyer's name on the sale.
    counterparty: str
    buyer_party_id: uuid.UUID | None
    # In the receipt's currency.
    amount: Decimal4
    received_on: date
    reference: str | None
    reversed_at: datetime | None
    reversal_reason: str | None


class PaymentDetail(PaymentRead):
    allocations: list[AllocationRead]
    reversed_allocations: list[AllocationRead] = Field(default_factory=list)
    # Parts held as advances for orders (ADR 0121), released ones included.
    advances: list[AdvanceRead] = Field(default_factory=list)
    # Gain or loss on its allocations, applications of its advances included (ADR 0123).
    realised_fx: RealisedFx | None = None
    # Forward contracts used for this receipt (#240); the realised-FX figures above are unchanged.
    forward_utilisations: list[ForwardUtilisationRead] = Field(default_factory=list)
    # --- #910 scrip-sale receipts that use this receipt, reversed ones included; and the sum of
    # the live ones
    scrip_sale_uses: list[ScripSaleUseRead] = Field(default_factory=list)
    scrip_sales_amount: Decimal4 = Decimal(0)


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
    # --- #258 bank statements: the statement kept for this file (null when it holds no line)
    statement_id: uuid.UUID | None = None
    # True when this file (same bytes) was uploaded before: nothing new was kept.
    already_imported: bool = False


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
    version: int = 1
    archived_at: datetime | None = None


class FxRateUpdate(StrictModel):
    """Correct a rate nobody has used yet (PATCH: only the fields sent change)."""

    rate: RateIn | None = None
    rate_date: date | None = None
    source: FxRateSource | None = None


# ---------------------------------------------------------------- ageing report (ADR 0103)


class AgeingAmount(BaseModel):
    bucket: AgeingBucket
    label: str
    amount: Decimal4 | None
    count: int


class AgeingCurrency(BaseModel):
    """Open invoices in one currency: per bucket, in total, and the LC-secured part."""

    currency: str
    buckets: list[AgeingAmount]
    total: Decimal4 | None
    count: int
    secured: Decimal4 | None
    unsecured: Decimal4 | None
    # Advances held for the buyer's orders, not yet applied (ADR 0121 §7), and what is owed
    # net of them (negative: we hold more than is owed).
    advances_held: Decimal4 | None = None
    net: Decimal4 | None = None


class AgeingBase(BaseModel):
    """The same figures in the base currency, at the rates listed; null while a rate is
    missing."""

    currency: str
    buckets: list[AgeingAmount]
    total: Decimal4 | None
    secured: Decimal4 | None
    unsecured: Decimal4 | None
    advances_held: Decimal4 | None = None
    net: Decimal4 | None = None


class AgeingRateUsed(BaseModel):
    """1 `currency` = `rate` base currency, from the recorded rate (or its inverse)."""

    currency: str
    rate: Rate8
    rate_date: date
    source: FxRateSource
    fx_rate_id: uuid.UUID
    inverse: bool


class AgeingGroup(BaseModel):
    key: str
    label: str
    currencies: list[AgeingCurrency]
    base: AgeingBase | None


class AgeingReport(BaseModel):
    as_of: date
    time_zone: str
    base_currency: str
    amounts_visible: bool
    group_by: str | None
    buckets: list[LabelledCode]
    totals: list[AgeingCurrency]
    base: AgeingBase | None
    rates: list[AgeingRateUsed]
    missing_rates: list[str]
    groups: list[AgeingGroup]
    next_cursor: str | None = None


# ---------------------------------------------------------------- reminders list (ADR 0103)


class ReminderListItem(BaseModel):
    invoice: InvoiceRead
    state: ReminderState
    state_label: str
    days_overdue: int
    reminders_count: int
    last_reminder: ReminderRead | None
    # The tone the next reminder would take today, and whether one can be drafted now.
    next_tone: ReminderTone | None
    next_tone_label: str | None
    can_draft: bool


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
    # Advances held for orders and not yet applied, per currency (ADR 0121).
    advances_held: list[CurrencyAmount] = Field(default_factory=list)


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
    # None for an opening entry: realised before the workspace started (ADR 0114 §3).
    payment_id: uuid.UUID | None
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
    customs_declaration_id: uuid.UUID | None = None
    filing_name: str | None
    # Drafted data for a person to file; EximFlow never files it.
    filing_draft: dict[str, str | None] | None
    version: int


class RealisationOpening(StrictModel):
    """A realisation entry whose payment came before the workspace started (an open-balance
    import, ADR 0114 §3): how much of the invoice was realised when, and the pack stage reached
    (not the last: a complete entry isn't open)."""

    invoice_id: uuid.UUID
    amount: Money
    realised_on: date
    payment_reference: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None
    ) = None
    stage: StageCode
    stage_reference: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None
    ) = None
    stage_date: date | None = None
    declaration_ref: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] | None
    ) = None
    declaration_date: date | None = None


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
    # The shipping bill recorded in customs; its number, date and facts are used (ADR 0104).
    customs_declaration_id: uuid.UUID | None = None
    declaration_ref: Ref | None = None
    declaration_date: date | None = None
    declaration_data: Facts = Field(default_factory=dict)
    # One of the programme's claim types (GET /country-packs/{code} lists them), if it has any.
    claim_type: ClaimTypeCode | None = None
    # Leave empty to have the pack compute it from the programme's claim window (ADR 0126).
    claim_deadline: date | None = None
    broker_party_id: uuid.UUID | None = None
    notes: Notes | None = None

    _facts = field_validator("declaration_data")(_scalar_facts)


class IncentiveUpdate(StrictModel):
    """Only the fields sent change (PATCH)."""

    invoice_id: uuid.UUID | None = None
    customs_declaration_id: uuid.UUID | None = None
    declaration_ref: Ref | None = None
    declaration_date: date | None = None
    declaration_data: Facts | None = None
    currency: CurrencyCode | None = None
    expected_amount: MoneyOrZero | None = None
    claimed_amount: MoneyOrZero | None = None
    received_amount: MoneyOrZero | None = None
    status: IncentiveStatus | None = None
    claim_type: ClaimTypeCode | None = None
    # A date sets it by hand; null hands it back to the pack's claim window.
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
    # incentive / refund / drawback / relief (ADR 0126); a relief is discharged, not credited.
    programme_kind: str
    claim_type: str | None = None
    claim_type_name: str | None = None
    shipment_id: uuid.UUID
    invoice_id: uuid.UUID | None
    declaration_ref: str | None
    declaration_date: date | None
    declaration_data: dict[str, JsonValue]
    declaration_fields: list[str]
    customs_declaration_id: uuid.UUID | None = None
    currency: str | None
    amounts_visible: bool
    expected_amount: Decimal4 | None
    claimed_amount: Decimal4 | None
    # `person` (entered) or `declaration` (from the filed shipping bill, kept in step) (#703).
    claimed_amount_source: Literal["person", "declaration"] | None = None
    received_amount: Decimal4 | None
    status: IncentiveStatus
    status_label: str
    blockers: list[BlockerRead]
    claim_deadline: date | None
    # `pack` (from the claim window, recomputed on every write) or `person`.
    deadline_source: str | None = None
    # The rule the pack counted from, when it computed the deadline.
    deadline_basis: str | None = None
    # False when the window awaits confirmation against a primary source (see docs VERIFY.md).
    deadline_verified: bool | None = None
    scrip_ref: str | None
    broker_party_id: uuid.UUID | None
    amendment_approval_id: uuid.UUID | None
    notes: str | None
    created_at: datetime
    version: int


# ---------------------------------------------------------------- inward remittances (ADR 0104)

PurposeCodeIn = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(min_length=1, max_length=16),
]
BankCode = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(min_length=1, max_length=20),
]


class RemittanceCreate(StrictModel):
    """Record an inward remittance message (India: an IRM) as the bank reported it."""

    reference: Ref
    remittance_date: date
    currency: CurrencyCode
    amount: Money
    issue_date: date | None = None
    purpose_code: PurposeCodeIn | None = None
    remitter_name: Name | None = None
    remitter_country: (
        Annotated[
            str,
            BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
            StringConstraints(pattern=r"^[A-Z]{2}$"),
        ]
        | None
    ) = None
    bank_code: BankCode | None = None
    branch_code: BankCode | None = None
    payment_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None
    notes: Notes | None = None


class RemittanceLine(StrictModel):
    """Part of the remittance mapped to an invoice and/or a shipping bill (by its customs
    declaration id, or its number, date and port)."""

    amount: Money
    invoice_id: uuid.UUID | None = None
    customs_declaration_id: uuid.UUID | None = None
    declaration_ref: Ref | None = None
    declaration_date: date | None = None
    port_code: (
        Annotated[
            str,
            BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
            StringConstraints(pattern=r"^[A-Z0-9]{3,10}$"),
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def _target(self) -> RemittanceLine:
        if (
            self.invoice_id is None
            and self.customs_declaration_id is None
            and self.declaration_ref is None
        ):
            raise ValueError("Name an invoice or a shipping bill for each line.")
        if self.declaration_ref is None and (
            self.declaration_date is not None or self.port_code is not None
        ):
            raise ValueError("Give the shipping bill number with its date and port.")
        return self


class RemittanceAllocate(StrictModel):
    lines: Annotated[list[RemittanceLine], Field(min_length=1, max_length=20)]


class RemittanceAllocationRead(BaseModel):
    id: uuid.UUID
    remittance_id: uuid.UUID
    amount: Decimal4
    currency: str
    invoice_id: uuid.UUID | None
    invoice_ref: str | None
    shipment_id: uuid.UUID | None
    customs_declaration_id: uuid.UUID | None
    declaration_ref: str | None
    declaration_date: date | None
    port_code: str | None
    created_at: datetime
    reversed_at: datetime | None
    reversed_by: uuid.UUID | None
    reversal_reason: str | None


class RemittanceRead(BaseModel):
    id: uuid.UUID
    pack_code: str
    scheme: str
    reference_label: str
    reference: str
    issue_date: date | None
    remittance_date: date
    currency: str
    amount: Decimal4
    allocated_amount: Decimal4
    available_amount: Decimal4
    status: RemittanceStatus
    status_label: str
    purpose_code: str | None
    purpose_label: str | None
    # False when the pack says no certificate (e-BRC) can come from this purpose code.
    certificate_eligible: bool
    remitter_name: str | None
    remitter_country: str | None
    bank_code: str | None
    branch_code: str | None
    payment_id: uuid.UUID | None
    customer_id: uuid.UUID | None
    notes: str | None
    created_at: datetime
    version: int


class RemittanceDetail(RemittanceRead):
    allocations: list[RemittanceAllocationRead]
    reversed_allocations: list[RemittanceAllocationRead]


# ---------------------------------------------------------------- certificates (ADR 0104)


class CertificateRead(BaseModel):
    id: uuid.UUID
    pack_code: str
    name: str
    number: str
    issued_on: date
    status: CertificateStatus
    status_label: str
    match_status: CertificateMatch
    match_label: str
    match_note: str | None
    match_note_label: str | None
    bill_ref: str | None
    declaration_ref: str | None
    declaration_date: date | None
    port_code: str | None
    currency: str
    realised_amount: Decimal4
    realised_on: date
    utilisation: str | None
    source: CertificateSource
    realisation_ids: list[uuid.UUID]
    created_at: datetime


class CertificateIssueRead(BaseModel):
    line_no: int
    code: str
    detail: str


class CertificateImportResult(BaseModel):
    format: str
    name: str
    rows: int
    created: list[CertificateRead]
    rematched: list[CertificateRead]
    duplicates: int
    matched: int
    unmatched: int
    issues: list[CertificateIssueRead]


InvoicePage = Page[InvoiceRead]
PaymentPage = Page[PaymentRead]
RealisationPage = Page[RealisationRead]
IncentivePage = Page[IncentiveRead]
FxRatePage = Page[FxRateRead]
