"""Receivables, incoming payments and their allocations, FX rates, collections reminders,
realisation records and incentive claims (BUILD_PROMPT §8.10; schema_v0 §17 generalised per
ADR 0003; ADR 0043-0045).

Money is NUMERIC(18,4) in the row's currency; FX rates are NUMERIC(18,8). Ageing is computed from
`invoices.outstanding_amount` and `due_date` (no separate receivables table, ADR 0043).
Realisation stage codes and incentive programme codes are country-pack data, so they have a format
check rather than a value list.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import TradeDirection
from app.core.payment_constants import (
    AllocationMethod,
    CertificateMatch,
    CertificateSource,
    CertificateStatus,
    DeadlineSource,
    FxRateSource,
    IncentiveStatus,
    InvoiceKind,
    InvoiceNoteKind,
    InvoiceNoteStatus,
    InvoiceStatus,
    PaymentSource,
    PaymentStatus,
    RealisationStatus,
    ReminderTone,
    RemittanceStatus,
)
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)
from app.db.entities import EntityScopedMixin

Rate = Numeric(18, 8)
Confidence = Numeric(5, 4)


def _currency(column: str, *, nullable: bool = False) -> CheckConstraint:
    expr = f"{column} ~ '^[A-Z]{{3}}$'"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    return CheckConstraint(expr, name=f"{column}_format")


def _positive(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} > 0", name=f"{column}_positive")


def _non_negative(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} IS NULL OR {column} >= 0", name=f"{column}_non_negative")


class Invoice(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """A commercial or proforma invoice to a customer: the receivable once issued.

    Balance (ADR 0102): `outstanding = total + debited - credited - settled`, where credit and
    debit notes move `credited_amount`/`debited_amount` and allocations move `settled_amount`.
    A draft has no number yet and isn't a receivable."""

    __tablename__ = "invoices"
    __table_args__ = (
        Index("uq_invoices_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("kind", InvoiceKind),
        enum_check("status", InvoiceStatus),
        enum_check("trade_direction", TradeDirection),
        _currency("currency"),
        _positive("total_amount"),
        CheckConstraint(
            "settled_amount >= 0 AND credited_amount >= 0 AND debited_amount >= 0"
            " AND settled_amount + credited_amount <= total_amount + debited_amount",
            name="settled_range",
        ),
        CheckConstraint(
            "outstanding_amount = total_amount + debited_amount - credited_amount - settled_amount",
            name="outstanding_is_balance",
        ),
        CheckConstraint("due_date >= issue_date", name="due_after_issue"),
        CheckConstraint(
            "payment_terms_days IS NULL OR payment_terms_days >= 0", name="terms_non_negative"
        ),
        CheckConstraint("status <> 'cancelled' OR cancel_reason IS NOT NULL", name="cancel_reason"),
        CheckConstraint(
            "(status IN ('paid', 'credited'))"
            " = (outstanding_amount = 0 AND status NOT IN ('cancelled', 'draft'))",
            name="paid_when_settled",
        ),
        CheckConstraint("status <> 'credited' OR settled_amount = 0", name="credited_unpaid"),
        CheckConstraint(
            "status IN ('draft', 'cancelled') OR ref IS NOT NULL", name="ref_when_issued"
        ),
        CheckConstraint(
            "(booked_fx_rate IS NULL) = (booked_fx_rate_date IS NULL)"
            " AND (booked_fx_rate IS NULL) = (booked_base_currency IS NULL)",
            name="booked_rate_complete",
        ),
        CheckConstraint(
            "booked_fx_rate IS NULL OR booked_fx_rate > 0", name="booked_rate_positive"
        ),
        _currency("booked_base_currency", nullable=True),
        Index("ix_invoices_ageing", "tenant_id", "status", "due_date"),
        Index("ix_invoices_customer", "tenant_id", "customer_id", "status"),
        # Cross-record search and lookup by number (ADR 0075).
        Index(
            "ix_invoices_ref_trgm",
            "ref",
            postgresql_using="gin",
            postgresql_ops={"ref": "gin_trgm_ops"},
        ),
        # --- #53 an e-invoice reference always names its scheme (ADR 0281).
        CheckConstraint(
            "(e_invoice_reference IS NULL) = (e_invoice_scheme IS NULL)",
            name="e_invoice_scheme_with_reference",
        ),
    )

    # Null while a draft: the number is taken when it is finalised (ADR 0102).
    ref: Mapped[str | None] = mapped_column(String(64), default=None)
    kind: Mapped[str] = mapped_column(String(16), default=InvoiceKind.COMMERCIAL)
    status: Mapped[str] = mapped_column(String(16), default=InvoiceStatus.OPEN)
    trade_direction: Mapped[str] = mapped_column(String(8), default=TradeDirection.EXPORT)
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None, index=True
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    # References a payer may quote: the PI number and the buyer's PO number.
    pi_number: Mapped[str | None] = mapped_column(String(64), default=None)
    buyer_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    currency: Mapped[str] = mapped_column(String(3))
    issue_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    payment_terms_days: Mapped[int | None] = mapped_column(default=None)
    total_amount: Mapped[Decimal] = mapped_column()
    # Paid amounts plus shortfalls accepted as bank charges, in the invoice currency.
    settled_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # Live credit and debit notes (ADR 0102), in the invoice currency.
    credited_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default="0")
    debited_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default="0")
    outstanding_amount: Mapped[Decimal] = mapped_column()
    # Value date of the payment that settled it (for the buyer's payment pattern).
    settled_on: Mapped[date | None] = mapped_column(Date, default=None)
    cancel_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # When the invoice was numbered and locked (created issued, or a draft finalised).
    finalized_at: Mapped[datetime | None] = mapped_column(default=None)
    # The rate it was booked at when issued (ADR 0123): 1 `currency` = rate `booked_base_currency`.
    # A copy: editing the rate later never changes it. NULL in the base currency or without a rate.
    booked_fx_rate: Mapped[Decimal | None] = mapped_column(Rate, default=None)
    booked_fx_rate_date: Mapped[date | None] = mapped_column(Date, default=None)
    booked_fx_rate_source: Mapped[str | None] = mapped_column(String(16), default=None)
    booked_fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("fx_rates.id", ondelete="SET NULL"), default=None
    )
    booked_base_currency: Mapped[str | None] = mapped_column(String(3), default=None)

    # --- #53 invoice tax treatment and e-invoice reference (ADR 0281, migration 0352)
    # The seller pack's treatment the invoice is issued under (`TaxTreatment.code`), and the
    # snapshot of it taken at finalise: {code, name, effect, legal_basis, legend,
    # legend_verbatim, status, sources}.
    tax_treatment_code: Mapped[str | None] = mapped_column(String(48), default=None)
    tax_treatment: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # The e-invoice reference obtained elsewhere (EximFlow records it, never issues it).
    e_invoice_scheme: Mapped[str | None] = mapped_column(String(32), default=None)
    e_invoice_reference: Mapped[str | None] = mapped_column(String(128), default=None)
    e_invoice_qr: Mapped[str | None] = mapped_column(Text, default=None)
    e_invoice_recorded_at: Mapped[datetime | None] = mapped_column(default=None)


class InvoiceNote(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """A credit or debit note against an invoice (INV-03, ADR 0102). Issued when created; its
    amount is part of the invoice's `credited_amount` or `debited_amount` until cancelled."""

    __tablename__ = "invoice_notes"
    __table_args__ = (
        Index("uq_invoice_notes_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("kind", InvoiceNoteKind),
        enum_check("status", InvoiceNoteStatus),
        _currency("currency"),
        _positive("amount"),
        CheckConstraint(
            "tax_amount IS NULL OR (tax_amount >= 0 AND tax_amount <= amount)", name="tax_range"
        ),
        CheckConstraint("status <> 'cancelled' OR cancel_reason IS NOT NULL", name="cancel_reason"),
    )

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True
    )
    kind: Mapped[str] = mapped_column(String(8))
    ref: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=InvoiceNoteStatus.ISSUED)
    note_date: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    # The whole adjustment, tax included; `tax_amount` is the tax part of it (pack-labelled).
    amount: Mapped[Decimal] = mapped_column()
    tax_amount: Mapped[Decimal | None] = mapped_column(default=None)
    reason: Mapped[str] = mapped_column(String(500))
    cancel_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(default=None)


class PaymentReceived(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """Money in, as the bank advice or statement shows it."""

    __tablename__ = "payments_received"
    __table_args__ = (
        enum_check("source", PaymentSource),
        enum_check("status", PaymentStatus),
        _currency("currency"),
        _currency("converted_currency", nullable=True),
        _positive("amount"),
        _non_negative("bank_charges"),
        CheckConstraint(
            "allocated_amount >= 0 AND allocated_amount <= amount", name="allocated_range"
        ),
        CheckConstraint(
            "(converted_amount IS NULL) = (converted_currency IS NULL)"
            " AND (converted_amount IS NULL) = (fx_rate IS NULL)"
            " AND (converted_amount IS NULL) = (fx_rate_date IS NULL)",
            name="conversion_complete",
        ),
        CheckConstraint("fx_rate IS NULL OR fx_rate > 0", name="fx_rate_positive"),
        Index(
            "uq_payments_received_dedupe",
            "tenant_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
        ),
        Index("ix_payments_received_status", "tenant_id", "status", "value_date"),
        Index("ix_payments_received_bank_reference", "tenant_id", "bank_reference"),
    )

    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    value_date: Mapped[date] = mapped_column(Date)
    payer_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    # As the bank shows it; untrusted text, used only for matching suggestions.
    payer_name: Mapped[str | None] = mapped_column(String(300), default=None)
    remitter_text: Mapped[str | None] = mapped_column(Text, default=None)
    bank_reference: Mapped[str | None] = mapped_column(String(120), default=None)
    bank_charges: Mapped[Decimal | None] = mapped_column(default=None)
    # When the bank converted the credit: what was credited, at which rate (quote per 1 unit).
    converted_amount: Mapped[Decimal | None] = mapped_column(default=None)
    converted_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    fx_rate: Mapped[Decimal | None] = mapped_column(Rate, default=None)
    fx_rate_date: Mapped[date | None] = mapped_column(Date, default=None)
    source: Mapped[str] = mapped_column(String(16), default=PaymentSource.MANUAL)
    # documents.id of the advice or statement, when there is one.
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    allocated_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    status: Mapped[str] = mapped_column(String(24), default=PaymentStatus.UNALLOCATED)
    # Our account the money landed in: the default account of the currency unless the person
    # chose another (ADR 0078).
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("company_bank_accounts.id", ondelete="SET NULL"), default=None
    )
    # Same bank line twice (re-imported statement) is refused by this key.
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)


class FxRateRecord(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    ArchiveMixin,
    Base,
):
    """An exchange rate the tenant recorded: 1 `base` = `rate` `quote` on `rate_date`. Archived,
    never deleted; one live rate per pair, day and source (ADR 0102)."""

    __tablename__ = "fx_rates"
    __table_args__ = (
        Index(
            "uq_fx_rates_tenant_pair_date_source",
            "tenant_id",
            "base",
            "quote",
            "rate_date",
            "source",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        enum_check("source", FxRateSource),
        _currency("base"),
        _currency("quote"),
        CheckConstraint("base <> quote", name="distinct_currencies"),
        CheckConstraint("rate > 0", name="rate_positive"),
    )

    base: Mapped[str] = mapped_column(String(3))
    quote: Mapped[str] = mapped_column(String(3))
    rate_date: Mapped[date] = mapped_column(Date)
    rate: Mapped[Decimal] = mapped_column(Rate)
    source: Mapped[str] = mapped_column(String(16), default=FxRateSource.MANUAL)


class PaymentAllocation(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """Part of a payment applied to an invoice (partial and multi-invoice allocations)."""

    __tablename__ = "payment_allocations"
    __table_args__ = (
        enum_check("method", AllocationMethod),
        _positive("amount"),
        _positive("invoice_amount"),
        CheckConstraint("bank_charges >= 0", name="bank_charges_non_negative"),
        CheckConstraint("(fx_rate IS NULL) = (fx_rate_date IS NULL)", name="fx_rate_has_date"),
        CheckConstraint("fx_rate IS NULL OR fx_rate > 0", name="fx_rate_positive"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        CheckConstraint(
            "reversed_at IS NOT NULL OR reversal_reason IS NULL", name="reversal_reason_reversed"
        ),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("payments_received.id", ondelete="RESTRICT"), index=True
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True
    )
    amount: Mapped[Decimal] = mapped_column()  # payment currency
    invoice_amount: Mapped[Decimal] = mapped_column()  # invoice currency
    bank_charges: Mapped[Decimal] = mapped_column(default=Decimal(0))  # invoice currency
    fx_rate: Mapped[Decimal | None] = mapped_column(Rate, default=None)
    fx_rate_date: Mapped[date | None] = mapped_column(Date, default=None)
    fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("fx_rates.id", ondelete="SET NULL"), default=None
    )
    method: Mapped[str] = mapped_column(String(16), default=AllocationMethod.CONFIRMED)
    confidence: Mapped[Decimal | None] = mapped_column(Confidence, default=None)
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Undone by a person (ADR 0102): kept for the record, no longer settling anything.
    reversed_at: Mapped[datetime | None] = mapped_column(default=None)
    reversed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reversal_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # Drawn from an advance held for the invoice's order (ADR 0121): an "application". `amount` is
    # then in the advance's currency and counts against the advance, not the receipt's free part.
    advance_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("order_advances.id", ondelete="RESTRICT"), default=None, index=True
    )


class PaymentSettings(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """Per-tenant matching and collections settings (one row per tenant, created on first use)."""

    __tablename__ = "payment_settings"
    __table_args__ = (
        Index("uq_payment_settings_tenant", "tenant_id", unique=True),
        _currency("auto_apply_currency", nullable=True),
        CheckConstraint(
            "(auto_apply_max_amount IS NULL) = (auto_apply_currency IS NULL)",
            name="auto_apply_has_currency",
        ),
        _non_negative("auto_apply_max_amount"),
        CheckConstraint(
            "auto_apply_min_confidence >= 0.5 AND auto_apply_min_confidence <= 1",
            name="auto_apply_confidence_range",
        ),
        CheckConstraint(
            "charges_tolerance_pct >= 0 AND charges_tolerance_pct <= 20", name="charges_pct_range"
        ),
        CheckConstraint(
            "reminder_min_gap_days >= 1 AND reminder_min_gap_days <= 60", name="gap_range"
        ),
    )

    # NULL: never auto-apply (the default). Same-currency payments only, no FX guesses.
    auto_apply_max_amount: Mapped[Decimal | None] = mapped_column(default=None)
    auto_apply_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    auto_apply_min_confidence: Mapped[Decimal] = mapped_column(Confidence, default=Decimal("0.95"))
    charges_tolerance_pct: Mapped[Decimal] = mapped_column(default=Decimal(5))
    # {currency: "amount"} caps of the bank-charges band; NULL = the built-in caps.
    charges_caps: Mapped[dict[str, str] | None] = mapped_column(JSONB, default=None)
    reminders_enabled: Mapped[bool] = mapped_column(default=True)
    reminder_min_gap_days: Mapped[int] = mapped_column(default=7)


class PaymentReminder(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A reminder drafted for an invoice; the message itself is an approval (ADR 0044)."""

    __tablename__ = "payment_reminders"
    __table_args__ = (enum_check("tone", ReminderTone),)

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True
    )
    tone: Mapped[str] = mapped_column(String(16))
    days_overdue: Mapped[int] = mapped_column()
    drafted_on: Mapped[date] = mapped_column(Date)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", ondelete="SET NULL"), default=None
    )


class RealisationRecord(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """Proceeds of one invoice from one payment through the pack's realisation stages."""

    __tablename__ = "realisation_records"
    __table_args__ = (
        Index("uq_realisation_records_allocation", "allocation_id", unique=True),
        enum_check("status", RealisationStatus),
        _currency("currency"),
        _positive("amount"),
        CheckConstraint("current_stage ~ '^[a-z][a-z0-9_]{1,47}$'", name="stage_format"),
        # An opening entry (realised before the workspace started, ADR 0114) has neither.
        CheckConstraint(
            "(payment_id IS NULL) = (allocation_id IS NULL)", name="payment_with_allocation"
        ),
        Index("ix_realisation_records_status", "tenant_id", "status", "current_stage"),
    )

    pack_code: Mapped[str] = mapped_column(String(8))
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True
    )
    # The payment match that started it; None for an opening entry (ADR 0114), whose payment
    # was received before the workspace started (its reference is on the first timeline entry).
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payments_received.id", ondelete="RESTRICT"), default=None
    )
    allocation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payment_allocations.id", ondelete="RESTRICT"), default=None
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None
    )
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column()
    realised_on: Mapped[date] = mapped_column(Date)
    current_stage: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(16), default=RealisationStatus.OPEN)
    # [{"stage", "recorded_at", "occurred_on", "reference", "by"}], oldest first.
    timeline: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    deadline: Mapped[date | None] = mapped_column(Date, default=None)
    declaration_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    declaration_date: Mapped[date | None] = mapped_column(Date, default=None)
    # Drafted filing data (e.g. e-BRC); a person files it. Never filed by EximFlow.
    filing_draft: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    # The certificate (e-BRC) that completed it, when one was imported or linked (ADR 0104).
    certificate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("realisation_certificates.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The export declaration (shipping bill) it realises, when recorded in customs (ADR 0104).
    customs_declaration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="RESTRICT"), default=None, index=True
    )


class IncentiveClaim(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """A claim under a pack-defined export incentive programme, with its blockers."""

    __tablename__ = "incentive_claims"
    __table_args__ = (
        Index(
            "uq_incentive_claims_shipment_programme",
            "tenant_id",
            "shipment_id",
            "programme_code",
            unique=True,
        ),
        enum_check("status", IncentiveStatus),
        _currency("currency", nullable=True),
        CheckConstraint("programme_code ~ '^[A-Z][A-Z0-9_]{1,47}$'", name="programme_format"),
        CheckConstraint(
            "claim_type IS NULL OR claim_type ~ '^[A-Z][A-Z0-9_]{1,31}$'",
            name="claim_type_format",
        ),
        enum_check("deadline_source", DeadlineSource, nullable=True),
        CheckConstraint(
            "(claim_deadline IS NULL) = (deadline_source IS NULL)", name="deadline_has_source"
        ),
        Index("ix_incentive_claims_deadline", "tenant_id", "claim_deadline"),
        _non_negative("expected_amount"),
        _non_negative("claimed_amount"),
        _non_negative("received_amount"),
        CheckConstraint(
            "currency IS NOT NULL OR (expected_amount IS NULL AND claimed_amount IS NULL"
            " AND received_amount IS NULL)",
            name="amounts_have_currency",
        ),
        Index("ix_incentive_claims_status", "tenant_id", "status"),
        # #703: who the claimed amount came from (0733).
        CheckConstraint(
            "claimed_amount_source IS NULL OR claimed_amount_source IN ('person', 'declaration')",
            name="claimed_amount_source_values",
        ),
    )

    pack_code: Mapped[str] = mapped_column(String(8))
    programme_code: Mapped[str] = mapped_column(String(48))
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), default=None
    )
    declaration_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    declaration_date: Mapped[date | None] = mapped_column(Date, default=None)
    # The declaration in customs that `declaration_ref` names, once it is recorded there (ADR 0104).
    customs_declaration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="RESTRICT"), default=None, index=True
    )
    # Pack-defined facts from the declaration ({"rodtep_claimed": true, ...}).
    declaration_data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    currency: Mapped[str | None] = mapped_column(String(3), default=None)
    expected_amount: Mapped[Decimal | None] = mapped_column(default=None)
    claimed_amount: Mapped[Decimal | None] = mapped_column(default=None)
    # `person`: entered, never overwritten; `declaration`: filled from the filed shipping bill
    # and kept in step with it (#703).
    claimed_amount_source: Mapped[str | None] = mapped_column(String(16), default=None)
    received_amount: Mapped[Decimal | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(16), default=IncentiveStatus.ELIGIBLE)
    # [{"code", "message", "action"}] from the pack's rules, re-evaluated on every write.
    blockers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # The programme's claim type (ADR 0126), when it has types.
    claim_type: Mapped[str | None] = mapped_column(String(32), default=None)
    claim_deadline: Mapped[date | None] = mapped_column(Date, default=None)
    # `pack`: computed from the programme's claim window on every write; `person`: entered.
    deadline_source: Mapped[str | None] = mapped_column(String(8), default=None)
    scrip_ref: Mapped[str | None] = mapped_column(String(100), default=None)
    broker_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    amendment_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", ondelete="SET NULL"), default=None
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class InwardRemittance(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """A bank's message about money received from abroad (India: the IRM), mapped by a person to
    invoices and shipping bills for the realisation certificate (RLS-02/03, ADR 0104). It records
    no money of its own: payments do."""

    __tablename__ = "inward_remittances"
    __table_args__ = (
        Index("uq_inward_remittances_tenant_reference", "tenant_id", "reference", unique=True),
        enum_check("status", RemittanceStatus),
        _currency("currency"),
        _positive("amount"),
        CheckConstraint(
            "allocated_amount >= 0 AND allocated_amount <= amount", name="allocated_range"
        ),
        CheckConstraint(
            "remitter_country IS NULL OR remitter_country ~ '^[A-Z]{2}$'",
            name="remitter_country_format",
        ),
        Index("ix_inward_remittances_status", "tenant_id", "status", "remittance_date"),
    )

    pack_code: Mapped[str] = mapped_column(String(8))
    # The bank's reference (IRM number), as issued.
    reference: Mapped[str] = mapped_column(String(64))
    issue_date: Mapped[date | None] = mapped_column(Date, default=None)
    remittance_date: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column()
    allocated_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    status: Mapped[str] = mapped_column(String(24), default=RemittanceStatus.UNALLOCATED)
    purpose_code: Mapped[str | None] = mapped_column(String(16), default=None)
    remitter_name: Mapped[str | None] = mapped_column(String(300), default=None)
    remitter_country: Mapped[str | None] = mapped_column(String(2), default=None)
    # Pack-labelled bank codes (India: IFSC and AD code).
    bank_code: Mapped[str | None] = mapped_column(String(20), default=None)
    branch_code: Mapped[str | None] = mapped_column(String(20), default=None)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payments_received.id", ondelete="RESTRICT"), default=None, index=True
    )
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class RemittanceAllocation(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """Part of an inward remittance mapped to an invoice and/or a shipping bill (ADR 0104)."""

    __tablename__ = "inward_remittance_allocations"
    __table_args__ = (
        _positive("amount"),
        CheckConstraint("invoice_id IS NOT NULL OR declaration_ref IS NOT NULL", name="has_target"),
        CheckConstraint(
            "declaration_ref IS NOT NULL OR (declaration_date IS NULL AND port_code IS NULL)",
            name="declaration_parts",
        ),
        CheckConstraint(
            "reversed_at IS NOT NULL OR reversal_reason IS NULL", name="reversal_reason_reversed"
        ),
        Index("ix_inward_remittance_allocations_declaration", "tenant_id", "declaration_ref"),
    )

    remittance_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("inward_remittances.id", ondelete="RESTRICT"), index=True
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), default=None, index=True
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None
    )
    # The customs declaration (shipping bill) when it is recorded in customs (ADR 0104 §3).
    customs_declaration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="RESTRICT"), default=None
    )
    declaration_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    declaration_date: Mapped[date | None] = mapped_column(Date, default=None)
    port_code: Mapped[str | None] = mapped_column(String(16), default=None)
    amount: Mapped[Decimal] = mapped_column()  # remittance currency
    reversed_at: Mapped[datetime | None] = mapped_column(default=None)
    reversed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    reversal_reason: Mapped[str | None] = mapped_column(String(500), default=None)


class RealisationCertificate(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """A certificate of realised export proceeds (India: the e-BRC), imported or linked by a
    person, matched to realisation records (RLS-04, ADR 0104). Never filed by EximFlow."""

    __tablename__ = "realisation_certificates"
    __table_args__ = (
        Index("uq_realisation_certificates_tenant_number", "tenant_id", "number", unique=True),
        enum_check("status", CertificateStatus),
        enum_check("match_status", CertificateMatch),
        enum_check("source", CertificateSource),
        _currency("currency"),
        _positive("realised_amount"),
        Index("ix_realisation_certificates_match", "tenant_id", "match_status", "issued_on"),
    )

    pack_code: Mapped[str] = mapped_column(String(8))
    number: Mapped[str] = mapped_column(String(64))
    issued_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default=CertificateStatus.ACTIVE)
    match_status: Mapped[str] = mapped_column(String(16), default=CertificateMatch.UNMATCHED)
    # Why it isn't matched (a stable code), when it isn't.
    match_note: Mapped[str | None] = mapped_column(String(48), default=None)
    bill_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    declaration_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    declaration_date: Mapped[date | None] = mapped_column(Date, default=None)
    port_code: Mapped[str | None] = mapped_column(String(16), default=None)
    currency: Mapped[str] = mapped_column(String(3))
    realised_amount: Mapped[Decimal] = mapped_column()
    realised_on: Mapped[date] = mapped_column(Date)
    utilisation: Mapped[str | None] = mapped_column(String(24), default=None)
    source: Mapped[str] = mapped_column(String(16), default=CertificateSource.IMPORT)
    # Every certificate of one upload shares this id.
    import_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # The row as read from the file (strings), for the record.
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
