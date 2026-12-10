"""#40 AI runs API (screen AI-13)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

# AI activity: what a run did, in the words people see. Never model output.
AI_RUN_TASK_SUMMARIES: Final[dict[str, str]] = {
    "message_translate": "Translated a message",
    "intake_classify": "Read an incoming message",
    "requirement_extract": "Read an enquiry",
    "reply_draft": "Drafted a reply",
    "import_column_mapping": "Matched spreadsheet columns",
    "document_type": "Recognised a document",
    "document_fields": "Read a document",
    "buyer_po_extraction": "Read a buyer's purchase order",
    "coa_reading": "Read a certificate of analysis",
    "document_fields_payment": "Read a payment document",
    "document_fields_vision": "Read a scanned document",
    "document_fields_second_opinion": "Double-checked a document reading",
    "name_equivalence": "Checked a name difference between documents",
    "purser_chat": "Answered a question in chat",
    "purser_planner": "Planned an action in chat",
    "compose_assist": "Suggested wording for a document",
    "freight_quote_extraction": "Read a freight quote",
    "payment_advice_extraction": "Read a payment advice",
    "recovery_wording": "Worded a shipment update",
}
AI_RUN_DESK_LABELS: Final[dict[str, str]] = {
    "documentation": "Documentation desk",
    "logistics": "Logistics desk",
    "collections": "Collections desk",
    "sales": "Sales desk",
}
AI_RUN_DESK_SUMMARY: Final = "Planned the next steps on a record"
AI_RUN_FALLBACK_SUMMARY: Final = "AI task"
AI_RUN_ERRORS: Final[dict[str, str]] = {
    "not_found": "That AI run doesn't exist.",
    "subject_pair": "Send both subject_type and subject_id, or neither.",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
