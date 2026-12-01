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
    """`overdue` is not a status: it depends on today, so it is computed (ageing bucket)."""

    OPEN = "open"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    CANCELLED = "cancelled"


OPEN_INVOICE_STATUSES = frozenset({InvoiceStatus.OPEN, InvoiceStatus.PARTIALLY_PAID})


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


class IncentiveStatus(StrEnum):
    ELIGIBLE = "eligible"
    BLOCKED = "blocked"
    CLAIMED = "claimed"
    SANCTIONED = "sanctioned"
    RECEIVED = "received"
    REJECTED = "rejected"
    EXPIRED = "expired"


# Claims still expected to bring money in ("incentives due" on the summary).
OPEN_INCENTIVE_STATUSES = frozenset(
    {
        IncentiveStatus.ELIGIBLE,
        IncentiveStatus.BLOCKED,
        IncentiveStatus.CLAIMED,
        IncentiveStatus.SANCTIONED,
    }
)


class TimerKind(StrEnum):
    """Payments timers (ADR 0044). One per invoice and reminder step, deduped per invoice."""

    INVOICE_COLLECTION = "invoice.collection_check"
