"""#600 Purser run_report

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import PURSER, PURSER_TOOL_LABELS

PURSER_TOOL_LABELS["run_report"] = "a report"
PURSER.update(
    {
        "report_not_offered": "That report isn't available to you in this workspace.",
        "report_refused": (
            "Not run: some filters, the grouping or the sort don't fit this report. Its own "
            "filters, groupings and sortable columns are listed here."
        ),
    }
)
