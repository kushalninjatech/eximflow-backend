"""#632 Purser quotation handler

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import OUTBOX_ERRORS, PURSER

OUTBOX_ERRORS.update(
    {
        "quotation_entity_out_of_scope": (
            "Not done: the person who approved this can no longer work in this company's records."
        ),
        "quotation_draft_invalid": (
            "Not done: the drafted quotation can't be created as it stands. Create it in Sales → "
            "Quotations."
        ),
    }
)
PURSER["quotation_from_approval"] = (
    "Drafted with Purser and approved by {name}. Prices from: {refs}."
)
