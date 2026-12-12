"""#649 out-of-date documents

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import EVENT_LINES, TIMER_KIND_LABELS

EVENT_LINES["document.out_of_date_changed"] = (
    "Document {document_type_code} checked against its source data: out of date is {out_of_date}"
)
TIMER_KIND_LABELS["compose.staleness_check"] = (
    "a check of issued documents against their source data"
)
