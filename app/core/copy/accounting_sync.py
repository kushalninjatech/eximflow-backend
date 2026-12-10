"""#323 accounting sync (ADR 0395)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import TIMER_KIND_LABELS

ACCOUNTING_PROVIDER_LABELS: Final[dict[str, str]] = {
    "zoho_books": "Zoho Books",
    "xero": "Xero",
    "quickbooks": "QuickBooks Online",
}
ACCOUNTING_ACCOUNT_LABELS: Final[dict[str, str]] = {
    "export_sales": "Export sales",
    "domestic_sales": "Domestic sales",
    "credit_notes": "Sales returns and credits",
    "debit_notes": "Debit notes",
    "bank_charges": "Bank charges",
}
ACCOUNTING_ITEM_LABELS: Final[dict[str, str]] = {"sales": "Sales"}
ACCOUNTING_RECORD_LABELS: Final[dict[str, str]] = {
    "contact": "Customer",
    "invoice": "Invoice",
    "credit_note": "Credit note",
    "debit_note": "Debit note",
    "payment": "Payment",
}
ACCOUNTING_SYNC_ERRORS: Final[dict[str, str]] = {
    "mapping_missing_account": "Map the '{label}' account to a {provider} account.",
    "mapping_missing_tax": "Map the tax treatment '{label}' to a {provider} tax rate.",
    "mapping_missing_item": "Map the '{label}' item to a {provider} item.",
    "mapping_missing_bank_account": (
        "Map the bank account that receives {currency} payments to a {provider} bank account."
    ),
    "tax_default_label": "Invoices without a tax treatment",
    "rate_missing": (
        "{what} is in {currency} but EximFlow has no {currency} to {base} rate for {date}. Record "
        "the rate: {provider} gets EximFlow's rate, never its own."
    ),
    "source_missing": "The record this came from no longer exists.",
    "waiting_for": "Waits for {what} to reach {provider}.",
    "needs_reconnect": "{provider} needs you to sign in again. Reconnect it under Integrations.",
    "provider_rejected": "{provider} refused this: {detail}",
    "provider_unreachable": "{provider} could not be reached after {attempts} attempts.",
    "cancelled_before_sent": (
        "{what} was cancelled in EximFlow before it reached {provider}; nothing was sent."
    ),
    "nothing_to_void": "Nothing to void: {what} never reached {provider}.",
    "outcome_unknown": (
        "{provider} never confirmed whether it received {what}. Check {provider} and void it "
        "there if it is there."
    ),
}
ACCOUNTING: Final[dict[str, str]] = {
    "already_connected": (
        "{current} is already connected as this workspace's books. Disconnect it before "
        "connecting {provider}: two ledgers would book everything twice."
    ),
    "already_connected_race": (
        "Other books were connected to this workspace at the same moment. Refresh to see which."
    ),
    "tally_active": (
        "Tally sync is on for this workspace. Turn it off before connecting {provider}: two "
        "ledgers would book everything twice."
    ),
    "connected": "{provider} connected as the workspace's books",
    "reconnected": "{provider} reconnected",
    "needs_reconnect": "{provider} needs signing in again",
    "disconnected": "{provider} disconnected",
    "void_reason": "Cancelled in EximFlow: {reason}",
    "void_reason_none": "Cancelled in EximFlow",
    "invoice_line": "Invoice {ref}",
    "debit_note_line": "Debit note {ref} on invoice {invoice}",
    "credit_note_line": "Credit note {ref} on invoice {invoice}: {reason}",
}
ACCOUNTING_EVENTS: Final[dict[str, str]] = {
    "accounting.connected": "Accounting books connected",
    "accounting.needs_reconnect": "Accounting books need signing in again",
    "accounting.disconnected": "Accounting books disconnected",
}
TIMER_KIND_LABELS.update({"accounting.reconcile": "an accounting sync update"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
