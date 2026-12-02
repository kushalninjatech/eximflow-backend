"""Value sets for receivables, payments, collections, realisation and incentives (ADR 0043-0045).

Each mirrors a CHECK constraint in migration 0021 (ADR 0006). Lowest layer: imports nothing from
the app. Realisation stage codes and incentive programme codes are pack data (ADR 0045), so they
are plain strings here, not enums.
"""

from __future__ import annotations

from enum import StrEnum


class InvoiceKind(StrEnum):
    COMMERCIAL = "commercial"
    PROFORMA = "proforma"


class InvoiceStatus(StrEnum):
    """`overdue` is not a status: it depends on today, so it is computed (ageing bucket).

    `draft` has no number and isn't a receivable yet; `credited` is settled by credit notes alone
    (nothing paid), ADR 0102."""

    DRAFT = "draft"
    OPEN = "open"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    CREDITED = "credited"
    CANCELLED = "cancelled"


OPEN_INVOICE_STATUSES = frozenset({InvoiceStatus.OPEN, InvoiceStatus.PARTIALLY_PAID})
# Nothing more to collect: settled by money (and notes) or by credit notes alone.
SETTLED_INVOICE_STATUSES = frozenset({InvoiceStatus.PAID, InvoiceStatus.CREDITED})
# Issued invoices: numbered, receivables (open or settled), not cancelled.
ISSUED_INVOICE_STATUSES = OPEN_INVOICE_STATUSES | SETTLED_INVOICE_STATUSES


class InvoiceTransition(StrEnum):
    """Moves a person asks for with `POST /invoices/{id}/transitions` (ADR 0102)."""

    CANCELLED = "cancelled"


class InvoiceNoteKind(StrEnum):
    CREDIT = "credit"
    DEBIT = "debit"


class InvoiceNoteStatus(StrEnum):
    ISSUED = "issued"
    CANCELLED = "cancelled"


class PaymentSource(StrEnum):
    MANUAL = "manual"
    ADVICE_EMAIL = "advice_email"
    UPLOAD = "upload"
    STATEMENT_LINE = "statement_line"


class PaymentStatus(StrEnum):
    UNALLOCATED = "unallocated"
    PARTIALLY_ALLOCATED = "partially_allocated"
    ALLOCATED = "allocated"


class AllocationMethod(StrEnum):
    # A person confirmed it (from a suggestion or typed in).
    CONFIRMED = "confirmed"
    # Applied without a person, only under the tenant's auto-apply threshold (ADR 0043).
    AUTO = "auto"


class FxRateSource(StrEnum):
    MANUAL = "manual"
    BANK = "bank"
    REFERENCE = "reference"


class AgeingBucket(StrEnum):
    CURRENT = "current"
    D1_30 = "1_30"
    D31_60 = "31_60"
    D61_90 = "61_90"
    D90_PLUS = "90_plus"


BUCKET_ORDER: tuple[AgeingBucket, ...] = tuple(AgeingBucket)


class InvoiceGroupBy(StrEnum):
    CUSTOMER = "customer"
    BUCKET = "bucket"


class ReminderTone(StrEnum):
    """Escalating tone of a payment reminder, mildest first."""

    COURTESY = "courtesy"
    FRIENDLY = "friendly"
    FIRM = "firm"
    FINAL = "final"


TONE_ORDER: tuple[ReminderTone, ...] = tuple(ReminderTone)


class MatchKind(StrEnum):
    EXACT = "exact"
    BANK_CHARGES = "bank_charges"
    PARTIAL = "partial"
    MULTI_INVOICE = "multi_invoice"
    OVERPAYMENT = "overpayment"
    CURRENCY_MISMATCH = "currency_mismatch"


class MatchReason(StrEnum):
    AMOUNT_EXACT = "amount_exact"
    SHORT_BANK_CHARGES = "short_bank_charges"
    PARTIAL_PAYMENT = "partial_payment"
    OVERPAYMENT = "overpayment"
    SEVERAL_INVOICES = "several_invoices"
    REFERENCE_MATCH = "reference_match"
    BUYER_MATCH = "buyer_match"
    PAYER_NAME_MATCH = "payer_name_match"
    FX_CONVERTED = "fx_converted"
    NO_FX_RATE = "no_fx_rate"
    DUPLICATE_REFERENCE = "duplicate_reference"
    OTHER_BUYER = "other_buyer"


class RealisationStatus(StrEnum):
    OPEN = "open"
    COMPLETE = "complete"
    # The allocation that started it was undone (ADR 0102); kept for the record, never counted.
    CANCELLED = "cancelled"


class IncentiveStatus(StrEnum):
    ELIGIBLE = "eligible"
    BLOCKED = "blocked"
    CLAIMED = "claimed"
    SANCTIONED = "sanctioned"
    RECEIVED = "received"
    REJECTED = "rejected"
    EXPIRED = "expired"


class DeadlineSource(StrEnum):
    """Where a claim's deadline came from (ADR 0126): the pack's claim window, or a person."""

    PACK = "pack"
    PERSON = "person"


# Claims still expected to bring money in ("incentives due" on the summary).
OPEN_INCENTIVE_STATUSES = frozenset(
    {
        IncentiveStatus.ELIGIBLE,
        IncentiveStatus.BLOCKED,
        IncentiveStatus.CLAIMED,
        IncentiveStatus.SANCTIONED,
    }
)


class AgeingGroupBy(StrEnum):
    BUYER = "buyer"


class ReminderState(StrEnum):
    """Rows of the reminders list (REM-01): due soon, or past due."""

    DUE = "due"
    OVERDUE = "overdue"


class RemittanceStatus(StrEnum):
    """How much of an inward remittance is mapped to invoices or shipping bills (ADR 0104)."""

    UNALLOCATED = "unallocated"
    PARTIALLY_ALLOCATED = "partially_allocated"
    ALLOCATED = "allocated"


class CertificateStatus(StrEnum):
    """A realisation certificate as its issuer reports it (e-BRC: active or cancelled)."""

    ACTIVE = "active"
    CANCELLED = "cancelled"


class CertificateMatch(StrEnum):
    """Whether an imported certificate was matched to realisation records (ADR 0104)."""

    MATCHED = "matched"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"
    # Cancelled by the issuer: stored, never matched.
    SKIPPED = "skipped"


class CertificateSource(StrEnum):
    IMPORT = "import"
    MANUAL = "manual"


class TimerKind(StrEnum):
    """Payments timers (ADR 0044). One per invoice and reminder step, deduped per invoice."""

    INVOICE_COLLECTION = "invoice.collection_check"
