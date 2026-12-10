"""#179 AI twins base: compliance assistance, AI suggestions, the twins' document types

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import (
    AI_FEATURE_DESCRIPTIONS,
    AI_FEATURE_MANUAL,
    AI_FEATURE_NAMES,
    DOCUMENT_TYPES,
)

AI_FEATURE_NAMES.update({"compliance_assist": "Compliance suggestions"})
AI_FEATURE_DESCRIPTIONS.update(
    {
        "compliance_assist": (
            "Suggests HS and export-control codes and explains possible screening matches, each "
            "with its evidence. A person accepts or dismisses every suggestion: AI never clears a "
            "match or decides a code."
        ),
    }
)
AI_FEATURE_MANUAL.update(
    {
        "compliance_assist": "Choose the code and review each screening match yourself.",
    }
)
AI_SUGGESTIONS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that suggestion.",
    "evidence_required": "A suggestion needs evidence: what it was read from.",
    "evidence_invalid": (
        "Each piece of evidence needs its source and a quote or a place in it (page, field...)."
    ),
    "subject_unknown": "We can't attach suggestions to a {subject_type}.",
    "confidence_invalid": "Confidence must be between 0 and 1.",
    "already_decided": "This suggestion was already {status}.",
    "no_applier": (
        "Suggestions on a {subject_type} can't be applied here yet. Make the change on the "
        "record itself, then dismiss the suggestion."
    ),
    "accepted": "Accepted a suggestion on {subject_type} {field}",
    "dismissed": "Dismissed a suggestion on {subject_type} {field}",
}
AI_SUGGESTION_STATUS_LABELS: Final[dict[str, str]] = {
    "open": "Waiting for a person",
    "accepted": "Accepted",
    "dismissed": "Dismissed",
    "superseded": "Replaced by a newer suggestion",
}
DOCUMENT_TYPES.update(
    {
        "SPEC": "Product specification",
        "PRODUCT_CERT": "Product certificate",
        "KYC_ID": "Identity document (KYC)",
        "KYC_REGISTRATION": "Company registration document (KYC)",
        "KYC_ADDRESS": "Proof of address (KYC)",
        "SUPPLIER_BILL": "Supplier's bill for goods",
        "VENDOR_BILL": "Service bill (forwarder, broker)",
        "DEAL_CONFIRMATION": "FX deal confirmation",
        "GUARANTEE": "Bank guarantee",
        "INSURER_LIMIT": "Credit insurer's limit decision",
        "BANK_DISCREPANCY": "Bank discrepancy notice",
        "BOE_IN": "Bill of entry (India)",
        "CUSTOMS_DRAFT_IN": "Draft shipping bill / checklist (India)",
        "PROCEEDS_CERT_IN": "Export proceeds certificate (India: e-BRC / FIRA)",
        "BOE_AE": "Bill of entry (UAE)",
        "CUSTOMS_DRAFT_AE": "Draft customs declaration (UAE)",
        "CUSTOMS_DRAFT_EU": "Draft customs declaration (EU)",
    }
)
