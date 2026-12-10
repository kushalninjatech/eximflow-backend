"""Value sets for accounting sync with Zoho Books, Xero and QuickBooks Online (ADR 0395). Lowest
layer: no app imports.

Every enum stored in a column is mirrored by a CHECK constraint (ADR 0006); migration 0496 freezes
copies of the values.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class AccountingProviderKey(StrEnum):
    ZOHO_BOOKS = "zoho_books"
    XERO = "xero"
    QUICKBOOKS = "quickbooks"


class AccountingProviderMode(StrEnum):
    """`ACCOUNTING_PROVIDER_MODE`: the vendors' own APIs, or the in-memory fake (development and
    test only)."""

    LIVE = "live"
    FAKE = "fake"


class ConnectionStatus(StrEnum):
    CONNECTED = "connected"
    NEEDS_RECONNECT = "needs_reconnect"  # the provider refused our tokens; sign in again
    DISCONNECTED = "disconnected"


# A connection in one of these is the workspace's ledger: sync items are queued for it.
ACTIVE_CONNECTION_STATUSES: Final = frozenset(
    {ConnectionStatus.CONNECTED, ConnectionStatus.NEEDS_RECONNECT}
)


class MappingKind(StrEnum):
    ACCOUNT = "account"
    TAX = "tax"
    ITEM = "item"
    BANK_ACCOUNT = "bank_account"


class AccountKey(StrEnum):
    """The accounts a workspace maps (`accounting_mappings.local_key` for kind `account`)."""

    EXPORT_SALES = "export_sales"  # invoices to customers abroad
    DOMESTIC_SALES = "domestic_sales"  # invoices to customers in the workspace's country
    CREDIT_NOTES = "credit_notes"
    DEBIT_NOTES = "debit_notes"
    BANK_CHARGES = "bank_charges"  # what the bank kept from a receipt


class ItemKey(StrEnum):
    SALES = "sales"


# Mapping fall-backs: an invoice without a tax treatment, a receipt without (or with an unmapped)
# bank account.
DEFAULT_KEY: Final = "default"
# Providers whose invoice lines need an item (QuickBooks sales lines name one). TODO(verify) in
# the adapter tickets.
ITEM_REQUIRED: Final = frozenset({AccountingProviderKey.QUICKBOOKS})


class SyncRecordType(StrEnum):
    """The EximFlow record a sync item comes from."""

    CONTACT = "contact"  # a customer (parties.id)
    INVOICE = "invoice"
    CREDIT_NOTE = "credit_note"  # invoice_notes.id, kind credit
    DEBIT_NOTE = "debit_note"  # invoice_notes.id, kind debit; pushed as an invoice
    PAYMENT = "payment"  # payment_allocations.id: one receipt per live allocation


class SyncAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    VOID = "void"


class AccountingSyncStatus(StrEnum):
    PENDING = "pending"  # due to send at `next_attempt_at`
    WAITING = "waiting"  # can't be built or sent until a person acts (mapping, rate, reconnect)
    SENDING = "sending"  # handed to the provider; its outcome is not recorded yet
    DONE = "done"
    FAILED = "failed"  # refused by the provider, or unreachable after every attempt
    # The record was cancelled before this reached the books (or a void found nothing to void):
    # kept as the log, never sent.
    CANCELLED = "cancelled"


# Not sent yet, or not answered for certain: a cancelled record's create in one of these is
# cancelled only when it was never attempted or its only attempt was refused outright
# (`DEFINITE_REFUSALS`); otherwise the provider may hold the document and it is voided.
UNSENT_STATUSES: Final = frozenset(
    {AccountingSyncStatus.PENDING, AccountingSyncStatus.WAITING, AccountingSyncStatus.FAILED}
)


class SyncErrorCode(StrEnum):
    """`accounting_sync_items.error_code`; each keys `copy.ACCOUNTING_SYNC_ERRORS`."""

    MAPPING_MISSING = "mapping_missing"
    RATE_MISSING = "rate_missing"
    SOURCE_MISSING = "source_missing"
    WAITING_FOR = "waiting_for"
    NEEDS_RECONNECT = "needs_reconnect"
    PROVIDER_REJECTED = "provider_rejected"
    PROVIDER_UNREACHABLE = "provider_unreachable"
    # The record was cancelled before the item reached the books (status `cancelled`).
    CANCELLED_BEFORE_SENT = "cancelled_before_sent"
    # A void of a document the provider may hold (an attempt went unanswered) but whose id we
    # never got: a person checks the books.
    OUTCOME_UNKNOWN = "outcome_unknown"


# Answers that prove the attempt created nothing in the books.
DEFINITE_REFUSALS: Final = frozenset(
    {SyncErrorCode.PROVIDER_REJECTED, SyncErrorCode.NEEDS_RECONNECT}
)


class AccountingTimer(StrEnum):
    # Reconcile one record's sync items after a domain event (ADR 0395 §7, as Tally's).
    RECONCILE = "accounting.reconcile"


# A payment's rate may be at most this old when the bank didn't convert it (ADR 0395 §5).
RATE_MAX_AGE_DAYS: Final = 31
MAX_ATTEMPTS: Final = 8
BACKOFF_BASE_S: Final = 30.0
BACKOFF_CAP_S: Final = 3600.0
LOCAL_KEY_MAX: Final = 64
IDEMPOTENCY_KEY_MAX: Final = 200
ERROR_MESSAGE_MAX: Final = 500
