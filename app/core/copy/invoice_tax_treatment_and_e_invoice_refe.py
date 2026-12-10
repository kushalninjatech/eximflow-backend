"""#53 invoice tax treatment and e-invoice reference (ADR 0281)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import PAYMENT_EVENTS, PAYMENTS

PAYMENTS.update(
    {
        "tax_treatment_unknown": (
            "{code} isn't a tax treatment of the seller's country pack for this invoice's date "
            "and direction. Pick one of the treatments listed for the invoice."
        ),
        "e_invoice_scheme_unknown": (
            "{scheme} isn't an e-invoice scheme of the seller's country pack."
        ),
        "e_invoice_reference_invalid": (
            "That doesn't look like a {scheme} reference. Copy it exactly as the portal or your "
            "provider issued it."
        ),
        "e_invoice_locked": (
            "An e-invoice reference can be recorded only on a draft or an open invoice."
        ),
        "e_invoice_recorded": "{label} recorded",
    }
)
PAYMENT_EVENTS.update(
    {
        "invoice.tax_treatment_changed": "Invoice tax treatment changed",
        "invoice.e_invoice_recorded": "E-invoice reference recorded",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
