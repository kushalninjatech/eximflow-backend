"""#322 claim evidence

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.claims import CLAIM_EVENTS, CLAIMS

CLAIMS.update(
    {
        "document_not_found": "We couldn't find that document in this workspace.",
        "evidence_not_found": "We couldn't find that evidence on this claim.",
        "evidence_file_or_document": "Send either a file or an existing document, not both and "
        "not neither.",
        "evidence_duplicate": "That document is already attached to this claim.",
        "survey_report_unknown": "The survey report must be one of this claim's evidence files.",
        "evidence_added": "{kind} added: {name}",
        "evidence_removed": "Evidence removed: {name}",
        "evidence_added_audit": "Evidence {name} added to claim {ref}",
        "evidence_removed_audit": "Evidence {name} removed from claim {ref}",
        "former_member": "Former member",
        "document_not_current": "That document has a newer version; attach the current one.",
    }
)
CLAIM_EVIDENCE_KIND_LABELS: Final[dict[str, str]] = {
    "photo": "Photo",
    "survey_report": "Survey report",
    "lab_report": "Lab report",
    "invoice": "Invoice",
    "packing_list": "Packing list",
    "bill_of_lading": "Bill of lading",
    "delivery_receipt": "Delivery receipt",
    "correspondence": "Correspondence",
    "credit_note": "Credit note",
    "other": "Other",
}
CLAIM_EVENTS.update(
    {
        "claim.evidence_added": "Claim evidence added",
        "claim.evidence_removed": "Claim evidence removed",
    }
)
