"""#496 e-invoice send/share gate (ADR 0453)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import PAYMENTS, SCAN_FINDING_LABELS

PAYMENTS.update(
    {
        "e_invoice_reference_missing": (
            "Record the {label} for invoice {refs} before you send or share it: an invoice in "
            "scope of e-invoicing isn't valid without it."
        ),
        "e_invoice_locked": (
            "An e-invoice reference can be recorded on a draft or open invoice, or once on a "
            "paid or part-paid invoice that has none yet."
        ),
    }
)
SCAN_FINDING_LABELS.update(
    {
        "e_invoice_reference_missing": (
            "The invoice it carries has no e-invoice reference yet: record it before approving"
        ),
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
