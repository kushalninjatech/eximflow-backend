"""#349 import lc (ADR 0397)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import (
    ACTION_LABELS,
    EVENT_LINES,
    LC_LIFECYCLE,
    LC_STATUS_LABELS,
    LETTERS_OF_CREDIT,
)

LC_STATUS_LABELS.update(
    {
        "application_draft": "Application draft",
        "applied": "Applied to the bank",
        "issued": "Issued",
    }
)
LC_ROLE_LABELS: Final[dict[str, str]] = {
    "beneficiary": "Export LC (we are the beneficiary)",
    "applicant": "Import LC (we are the applicant)",
}
LC_LIFECYCLE.update(
    {
        "issue_details_required": (
            "Enter the LC number and issue date the bank gave before marking the LC issued."
        ),
        "approval_required": "Submitting an LC application goes through Approvals.",
        "application_changed": (
            "This LC application changed after it was submitted for approval; reject this "
            "approval and submit the application again."
        ),
        "application_created": "Import LC application {ref} drafted ({currency} {amount})",
        "application_submitted": "Import LC application {ref} submitted for approval",
        "application_approved": "Import LC application {ref} approved: applied to the bank",
        "link_not_for_applicant": (
            "Import LCs aren't linked to sales orders or shipments here yet: the purchase order "
            "is their link."
        ),
        "finance_only": "Import LCs are finance records: your role can't see or change them.",
        "no_number": "application",
    }
)
LETTERS_OF_CREDIT.update(
    {
        "purchase_order_not_found": "Purchase order not found.",
        "purchase_order_not_import": (
            "An import LC pays for an import purchase order; {ref} isn't an import."
        ),
        "purchase_order_cancelled": "Purchase order {ref} is cancelled.",
        "purchase_order_not_priced": (
            "Price purchase order {ref} first: the LC amount is its total."
        ),
        "beneficiary_not_supplier": (
            "The beneficiary of an import LC is a supplier: choose a party with the supplier role."
        ),
        "expiry_past": "The expiry date of an LC application can't be in the past.",
        "application_reasoning": (
            "Submitting this application asks the bank to issue an LC of {currency} {amount} in "
            "favour of {beneficiary}, using the company's credit line."
        ),
        "application_if_approved": "The LC moves to Applied; record the LC number when issued.",
    }
)
ACTION_LABELS.update({"submit_lc_application": "Submit an LC application to the bank"})
EVENT_LINES.update(
    {
        "letter_of_credit.application_created": "Import LC application drafted",
        "letter_of_credit.application_submitted": "Import LC application submitted for approval",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
