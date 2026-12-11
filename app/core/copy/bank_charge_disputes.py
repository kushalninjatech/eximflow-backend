"""#876 bank charge disputes: the bank's answer on a receipt (errors and audit lines)."""

from __future__ import annotations

from typing import Final

BANK_CHARGE_DISPUTE: Final[dict[str, str]] = {
    "not_found": "We couldn't find that answer from the bank.",
    "dispute_exists": (
        "The bank's answer is already recorded for this receipt. Archive it first to record a "
        "different one."
    ),
    "no_bank_charges": "This receipt has no bank charges to dispute.",
    "refund_above_charges": "The refund is more than the bank charges on this receipt.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "already_archived": "This answer is already archived.",
    "refund_needs_amount": "Enter the amount the bank refunded.",
    "declined_has_amount": "A declined dispute has no refunded amount.",
    # Audit summaries; {ref} is the receipt's bank reference or "the receipt of {date}".
    "refunded": "Bank refunded {amount} of the charges on {ref}",
    "declined": "Bank declined to refund the charges on {ref}",
    "archived": "Bank's answer on {ref} withdrawn",
    "receipt_ref": "the receipt of {date}",
}


# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
