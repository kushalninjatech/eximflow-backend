"""#99 report questions

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

REPORT_QUESTIONS: Final[dict[str, str]] = {
    "failed": "We couldn't match your question to a report. Open the report and set its filters yourself.",
    "no_report": "No report is open to your role here. Open the report and set its filters yourself.",
}
