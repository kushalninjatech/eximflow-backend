"""#64 AG2 wave base (ADR 0456): the four desks, Draft with AI, questions answered as reports

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import (
    AI_FEATURE_DESCRIPTIONS,
    AI_FEATURE_MANUAL,
    AI_FEATURE_NAMES,
    AUTOMATION_NAMES,
)

AUTOMATION_NAMES.update(
    {
        "documentation_desk": "Documentation desk",
        "logistics_desk": "Logistics desk",
        "collections_desk": "Collections desk",
        "sales_desk": "Sales desk",
    }
)
AI_FEATURE_NAMES.update(
    {
        "documentation_desk": "Documentation desk",
        "logistics_desk": "Logistics desk",
        "collections_desk": "Collections desk",
        "sales_desk": "Sales desk",
        "form_drafts": "Draft with AI",
        "report_questions": "Questions answered as reports",
    }
)
AI_FEATURE_DESCRIPTIONS.update(
    {
        "documentation_desk": (
            "Keeps each shipment's documents moving: chases drafts, runs checks and prepares "
            "corrections for you to approve."
        ),
        "logistics_desk": (
            "Keeps bookings and shipments on track: compares freight quotes, sends shipping "
            "instructions and keeps the buyer informed, with your approval."
        ),
        "collections_desk": (
            "Keeps payments coming in: prepares payment reminders and correction requests for "
            "you to approve."
        ),
        "sales_desk": (
            "Keeps enquiries and quotations moving: prepares follow-ups and sends quotations "
            "with your approval."
        ),
        "form_drafts": "Fills in a form from a document, a message or a short description.",
        "report_questions": "Answers a question by opening the right report with its filters set.",
    }
)
_AG2_DESK_MANUAL = "Work from the Next steps list on the record and take each action yourself."
AI_FEATURE_MANUAL.update(
    {
        "documentation_desk": _AG2_DESK_MANUAL,
        "logistics_desk": _AG2_DESK_MANUAL,
        "collections_desk": _AG2_DESK_MANUAL,
        "sales_desk": _AG2_DESK_MANUAL,
        "form_drafts": "Fill in the form by hand.",
        "report_questions": "Open the report and set its filters yourself.",
    }
)
