"""Value sets for Tally sync (ADR 0115-0118). Lowest layer: no app imports.

Every enum stored in a column is mirrored by a CHECK constraint (ADR 0006); migration 0060 freezes
copies of the values.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Final


class BridgeKeyStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class BridgeKeyState(StrEnum):
    """What the keys list shows: the stored status refined by the clock (rotation overlap)."""

    ACTIVE = "active"
    EXPIRING = "expiring"  # rotated: still accepted until `expires_at`
    EXPIRED = "expired"
    REVOKED = "revoked"


class SyncKind(StrEnum):
    """What a sync item does in Tally."""

    LEDGER = "ledger"  # a party's ledger master (create or alter)
    SALES_VOUCHER = "sales_voucher"
    RECEIPT_VOUCHER = "receipt_voucher"
    CREDIT_NOTE_VOUCHER = "credit_note_voucher"
    DEBIT_NOTE_VOUCHER = "debit_note_voucher"
    CANCEL_VOUCHER = "cancel_voucher"  # cancels a voucher an earlier item created
    # --- #654 purchase vouchers
    PURCHASE_VOUCHER = "purchase_voucher"  # an approved supplier bill
    PAYMENT_VOUCHER = "payment_voucher"  # a recorded supplier payment
    # --- end #654
    EXPORT_MASTERS = "export_masters"  # reads ledger/group/voucher type/stock item names


VOUCHER_KINDS: Final = frozenset(
    {
        SyncKind.SALES_VOUCHER,
        SyncKind.RECEIPT_VOUCHER,
        SyncKind.CREDIT_NOTE_VOUCHER,
        SyncKind.DEBIT_NOTE_VOUCHER,
        # --- #654 purchase vouchers
        SyncKind.PURCHASE_VOUCHER,
        SyncKind.PAYMENT_VOUCHER,
        # --- end #654
    }
)


class SyncSource(StrEnum):
    """The EximFlow record a sync item comes from (`source_type`)."""

    PARTY = "party"
    INVOICE = "invoice"
    INVOICE_NOTE = "invoice_note"
    PAYMENT_ALLOCATION = "payment_allocation"
    WORKSPACE = "workspace"  # masters exports
    # --- #654 purchase vouchers
    VENDOR_BILL = "vendor_bill"
    OUTGOING_PAYMENT = "outgoing_payment"
    # --- end #654


class TallySyncStatus(StrEnum):
    PENDING = "pending"  # waiting to be leased (or for its dependency)
    LEASED = "leased"  # a bridge has it
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # Tally refused it, or it could not reach Tally after every attempt
    NEEDS_ATTENTION = "needs_attention"  # can't be built (mapping, rate) or its outcome is unknown
    CANCELLED = "cancelled"  # the record was cancelled before it reached Tally
    SUPERSEDED = "superseded"  # a newer revision of the same record replaced it


# A person can press Retry on these.
RETRYABLE_STATUSES: Final = frozenset({TallySyncStatus.FAILED, TallySyncStatus.NEEDS_ATTENTION})
# The item is finished; nothing will change it by itself.
FINAL_STATUSES: Final = frozenset(
    {TallySyncStatus.SUCCEEDED, TallySyncStatus.CANCELLED, TallySyncStatus.SUPERSEDED}
)


class SyncOp(StrEnum):
    """Operations in the bridge protocol (docs/plans/C7-tally.md)."""

    LEDGER_UPSERT = "ledger.upsert"
    VOUCHER_CREATE = "voucher.create"
    VOUCHER_CANCEL = "voucher.cancel"
    MASTERS_EXPORT = "masters.export"


class ItemOutcome(StrEnum):
    """What the bridge reports per item."""

    CREATED = "created"
    ALTERED = "altered"
    CANCELLED = "cancelled"
    EXPORTED = "exported"
    REJECTED = "rejected"  # Tally refused it (errors, line errors, exception)
    UNREACHABLE = "unreachable"  # never reached Tally (not running, company closed, timeout)
    IN_DOUBT = "in_doubt"  # sent, but the bridge never saw the answer


SUCCESS_OUTCOMES: Final = frozenset(
    {ItemOutcome.CREATED, ItemOutcome.ALTERED, ItemOutcome.CANCELLED, ItemOutcome.EXPORTED}
)


class JobStatus(StrEnum):
    LEASED = "leased"
    COMPLETED = "completed"
    EXPIRED = "expired"


class MasterKind(StrEnum):
    LEDGER = "ledger"
    GROUP = "group"
    VOUCHER_TYPE = "voucher_type"
    STOCK_ITEM = "stock_item"


class CurrencyMode(StrEnum):
    """How foreign-currency records are posted. Only base-currency posting is verified against
    Tally's documentation (ADR 0117); foreign-currency vouchers are TODO(verify)."""

    BASE = "base"


class RateSource(StrEnum):
    """Which recorded FX rates may book a foreign invoice (`any` prefers reference, then bank,
    then manual on the same day, as the ageing report does)."""

    ANY = "any"
    REFERENCE = "reference"
    BANK = "bank"
    MANUAL = "manual"


class BillType(StrEnum):
    NEW_REF = "New Ref"
    AGST_REF = "Agst Ref"


class EntrySide(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"


class LedgerAction(StrEnum):
    CREATE = "create"
    ALTER = "alter"


class TallyTimer(StrEnum):
    # Reconcile one record's sync items after a domain event (ADR 0116).
    RECONCILE = "tally.reconcile"
    PARKED_RESULT = (
        "tally.parked_result"  # a job result posted while the workspace was held (ADR 0761)
    )


def purchase_key(bill_id: uuid.UUID, approved_at: datetime) -> str:
    """The idempotency key of a bill's purchase item: a bill sent back to draft and approved again
    is a new voucher (a new `approved_at`), #654."""
    return f"purchase:{bill_id}:{approved_at.isoformat()}"


# Tokens a party ledger name template may use.
LEDGER_NAME_TOKENS: Final = frozenset({"legal_name", "display_name", "country", "currency"})
DEFAULT_LEDGER_NAME_TEMPLATE: Final = "{legal_name}"
# Tally ledger and voucher names; kept well under Tally's own limits.
TALLY_NAME_MAX: Final = 200
BRIDGE_KEY_PREFIX: Final = "eftb_"


# --- #675 tally read-back (ADR 0733)
class TallyReviewReason(StrEnum):
    AMBIGUOUS = "ambiguous"  # several records match a name that appeared in Tally
    MISSING = "missing"  # a linked name is no longer in Tally


class TallyReviewStatus(StrEnum):
    OPEN = "open"
    LINKED = "linked"
    IGNORED = "ignored"


class TallyMatchedBy(StrEnum):
    AUTO = "auto"  # a unique, normalised name match
    PERSON = "person"  # a finance member linked it


# Names are re-read from Tally when the last export is older than this (checked on every lease).
MASTERS_REFRESH_HOURS: Final = 24
# --- end #675
