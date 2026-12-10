"""#690 onboarding review: proposals edited, accepted, linked or rejected (IMX-05)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

ONBOARDING_REVIEW: Final[dict[str, str]] = {
    "proposal_not_found": "This proposed record isn't part of the import.",
    "closed": "This import is closed. Its proposals can't be changed any more.",
    "proposal_decided": "This proposed record was already {status}. It can't be changed.",
    "kind_forbidden": "You don't have permission to add {kind}.",
    "field_unknown": "{field} isn't a field of a proposed {kind}.",
    "value_too_long": "{field} can be at most {limit} characters.",
    "proposal_invalid_one": "Fix 1 field before accepting: {messages}",
    "proposal_invalid_many": "Fix {count} fields before accepting: {messages}",
    "field_missing": "{label} is missing.",
    "field_invalid": "{label}: {detail}",
    "series_unknown": "{value} isn't a numbering series.",
    "ids_unique": "Each proposal can be listed only once.",
    "duplicate_not_found": (
        "The existing record this matches isn't available any more. Accept it as a new record "
        "or reject it."
    ),
    "audit.edited": "Changed a proposed {kind}: {fields}",
    "audit.accepted": "Accepted a proposed {kind}",
    "audit.linked": "Linked a proposed {kind} to the existing record",
    "audit.rejected": "Rejected a proposed {kind}",
    "status.created": "accepted",
    "status.linked": "linked to an existing record",
    "status.rejected": "rejected",
}
ONBOARDING_PROPOSAL_KINDS: Final[dict[str, str]] = {
    "party": "party",
    "product": "product",
    "company_registration": "registration",
    "company_bank_account": "bank account",
    "numbering_series": "numbering series",
}
# Proposal fields that aren't spreadsheet import fields (those use `IMPORT_FIELD_LABELS`).
ONBOARDING_PROPOSAL_FIELD_LABELS: Final[dict[str, str]] = {
    "default_incoterm": "Default Incoterm",
    "default_incoterm_place": "Default Incoterm place",
    "type_code": "Registration type",
    "number": "Number",
    "country": "Country",
    "issuer": "Issued by",
    "valid_to": "Valid until",
    "label": "Account label",
    "currency": "Currency",
    "account_holder": "Account holder",
    "bank_name": "Bank name",
    "bank_address": "Bank address",
    "account_number": "Account number",
    "iban": "IBAN",
    "swift_bic": "SWIFT/BIC",
    "routing_code": "Routing code",
    "routing_type": "Routing code type",
    "ad_code": "AD code",
    "key": "Series",
    "template": "Number format",
    "reset": "Restarts",
    "next_value": "Next number",
}
EVENT_LINES.update(
    {
        "onboarding_proposal.edited": "Proposed record changed: {fields}",
        "onboarding_proposal.accepted": "Proposed {kind} accepted",
        "onboarding_proposal.linked": "Proposed {kind} linked to an existing record",
        "onboarding_proposal.rejected": "Proposed {kind} rejected",
    }
)
SUBJECT_LABELS.setdefault("onboarding_proposal", "Proposed record")
