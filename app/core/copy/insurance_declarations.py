"""#252 insurance declarations (ADR 0354 "Declarations")

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS

INSURANCE_DECLARATIONS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that insurance declaration.",
    "policy_not_found": "We couldn't find that insurance policy.",
    "shipment_not_found": "We couldn't find that shipment.",
    "declaration_exists": "This shipment already has a live insurance declaration, {ref}.",
    "declaration_exists_race": "This shipment just got another live insurance declaration.",
    "policy_not_marine": "Declarations go under a marine policy, and {policy_no} isn't one.",
    "policy_not_valid_on_date": (
        "Policy {policy_no} covers {valid_from} to {valid_to}, not the sailing date {departure}."
    ),
    "mode_not_covered": "Policy {policy_no} doesn't cover {mode} shipments.",
    "declaration_currency_mismatch": (
        "The invoice and freight must be in the policy currency, {currency}. "
        "Convert them first: EximFlow doesn't guess exchange rates here."
    ),
    "freight_required": "{incoterm} prices leave out the freight. Enter the freight amount.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "certificate_no_required": "Enter the certificate number the insurer issued.",
    "declaration_transition_invalid": "A {from_status} declaration can't become {to_status}.",
    "declaration_not_draft": "Only a draft declaration can be changed.",
    "declaration_not_archivable": "Only a draft or cancelled declaration can be archived.",
    "reason_required": "Say why you are cancelling the declaration (at least 5 characters).",
    "details_required": (
        "Add the {field} for this declaration: the shipment doesn't have it to fill in."
    ),
    "policy_in_use": (
        "Policy {policy_no} has {count} live insurance declaration(s). "
        "Cancel or archive them before archiving the policy."
    ),
    "created": "Added insurance declaration {ref} for shipment {shipment_ref}",
    "updated": "Updated insurance declaration {ref}",
    "declared": "Recorded declaration {ref} as declared to the insurer",
    "certified": "Recorded certificate {certificate_no} on declaration {ref}",
    "cancelled": "Cancelled insurance declaration {ref}",
    "archived": "Archived insurance declaration {ref}",
}
INSURANCE_DECLARATION_EVENTS: Final[dict[str, str]] = {
    "insurance_declaration.created": "Insurance declaration added",
    "insurance_declaration.updated": "Insurance declaration changed",
    "insurance_declaration.declared": "Insurance declared to the insurer",
    "insurance_declaration.certified": "Insurance certificate recorded",
    "insurance_declaration.cancelled": "Insurance declaration cancelled",
    "insurance_declaration.archived": "Insurance declaration archived",
}
SUBJECT_LABELS.update({"insurance_declaration": "Insurance declaration"})
