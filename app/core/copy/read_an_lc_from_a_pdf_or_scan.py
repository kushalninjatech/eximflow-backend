"""#56 read an LC from a PDF or scan

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.ai_runs_api import AI_RUN_TASK_SUMMARIES

LC_READ: Final[dict[str, str]] = {
    "no_text": (
        "We couldn't find any text in this file. Upload a clearer copy, or paste the SWIFT text."
    ),
    "unreadable": (
        "We couldn't read SWIFT fields from this file. Upload a clearer copy, or paste the SWIFT "
        "text."
    ),
    "unsure_message_type": "message type (the document looks like {found})",
}
AI_RUN_TASK_SUMMARIES["lc_swift_read"] = "Read a letter of credit from a document"


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
