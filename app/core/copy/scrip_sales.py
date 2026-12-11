"""#868 scrip sales: payment due, money received matched to bank receipts, unpaid sales and the
register report. Extends the #315 scrip groups."""

from __future__ import annotations

from typing import Final

from app.core.copy.scrips import SCRIP_EVENTS, SCRIPS

SCRIPS.update(
    {
        "party_not_found": "We couldn't find that buyer in your parties.",
        "payment_due_before_sale": "The payment can't be due before the day of the sale.",
        "not_a_sale": "Money is received only for a transfer (a sale), not for a use.",
        "exceeds_sale_outstanding": "That is more than the {outstanding} still unpaid on this sale.",
        "receipt_date_future": "The date money was received can't be in the future.",
        "payment_not_found": "We couldn't find that payment.",
        "payment_currency_mismatch": "That payment is in {other}; this scrip is in {currency}.",
        "exceeds_payment_available": "That payment has only {available} left to match.",
        "receipt_not_found": "We couldn't find that payment on this sale.",
        "receipt_reversed": "That payment was already reversed.",
        "scrip_sale_has_receipts": (
            "Money is recorded against this sale. Reverse those payments first."
        ),
        "sale_payment_recorded": "Scrip {number}: {amount} received from {counterparty}",
        "sale_payment_reversed": (
            "Scrip {number}: {amount} received from {counterparty} reversed: {reason}"
        ),
        "payment_used_for_scrip_sale": "{amount} used for the sale of scrip {number}",
        "payment_released_from_scrip_sale": (
            "{amount} given back from the sale of scrip {number}: {reason}"
        ),
    }
)
SCRIP_EVENTS.update(
    {
        "scrip.sale_payment_recorded": "Payment for a scrip sale recorded",
        "scrip.sale_payment_reversed": "Payment for a scrip sale reversed",
    }
)
SCRIP_SALE_PAYMENT_STATUS_LABELS: Final[dict[str, str]] = {
    "unpaid": "Not paid",
    "part_paid": "Part paid",
    "paid": "Paid",
    "not_tracked": "Not tracked",
}

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
