"""#396 Outgoing payments settle supplier bills (ADR 0372)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import BUYING, MONEY

MONEY.update(
    {
        "vendor_bill_not_found": "We couldn't find that supplier bill.",
        "vendor_bill_not_payable": (
            "Supplier bill {ref} is {status}: pay a bill once it is approved and while money is "
            "still owed on it."
        ),
        "vendor_bill_wrong_party": (
            "Supplier bill {ref} is from a different supplier than this payee."
        ),
        "vendor_bill_currency_mismatch": (
            "Supplier bill {ref} is in {currency}; pay it in {currency}."
        ),
        "payment_exceeds_outstanding": (
            "That is more than is still owed on supplier bill {ref} ({left} left to pay)."
        ),
        "vendor_bill_settlement_mismatch": (
            "Supplier bill {ref} doesn't show this payment as paid, so it can't be taken off. "
            "Ask an admin to check the bill."
        ),
    }
)
BUYING.update(
    {
        "vendor_bill_has_payments": (
            "Payments are recorded against supplier bill {ref}. Cancel those payments first."
        ),
        "bill_settled_by": "Supplier bill {ref}: {amount} paid by {payment} ({outstanding} left)",
        "bill_settlement_reversed": (
            "Supplier bill {ref}: payment {payment} of {amount} cancelled ({outstanding} left)"
        ),
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
