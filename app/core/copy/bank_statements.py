"""#258 bank statements as records (ADR 0374)."""

from __future__ import annotations

from typing import Final

BANK_STATEMENTS: Final[dict[str, str]] = {
    "statement_not_found": "We couldn't find that bank statement.",
    "line_not_found": "We couldn't find that line on this statement.",
    "outgoing_payment_not_found": "We couldn't find that payment out.",
    "already_matched": "Payment out {ref} is already matched to another statement line.",
    "match_currency_mismatch": (
        "This line is in {line_currency}; payment out {ref} is in {payment_currency}, and no "
        "converted amount of it matches."
    ),
    "match_amount_mismatch": (
        "This line is {line_amount}; payment out {ref} is {payment_amount} "
        "(bank charges {charges}). The amounts have to agree within the bank charges."
    ),
    "match_type_unsupported": "A line can only be matched to a payment out.",
    "line_not_debit": "Only money going out can be matched to a payment out.",
    "line_not_unmatched": "This line is already {status}. Unmatch it first.",
    "line_not_resolved": "This line is neither matched nor ignored, so there is nothing to undo.",
    "credit_link_fixed": "This line is linked to the receipt it created and can't be unmatched.",
    "outgoing_payment_not_recorded": "Payment out {ref} isn't recorded yet, so it can't be matched.",
    "ignored_summary": "Line {line_no} of {ref} ignored: {reason}",
    "matched_summary": "Line {line_no} of {ref} matched to payment out {payment_ref}",
    "unmatched_summary": "Line {line_no} of {ref} reopened: {reason}",
    "imported_summary": "Bank statement {ref} kept: {lines} lines",
    "reconciled_summary": "Bank statement {ref} reconciled",
    "reopened_summary": "Bank statement {ref} reopened",
}
BANK_STATEMENT_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "Open",
    "reconciled": "Reconciled",
    "unresolved_account": "Account not recognised",
}
BANK_STATEMENT_EVENTS: Final[dict[str, str]] = {
    "bank_statement.imported": "Bank statement kept",
    "bank_statement.reconciled": "Bank statement reconciled",
}


# Wrapped for localisation (#799): later modules import the wrapped objects.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
