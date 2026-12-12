"""#23 autonomy gates (ADR 0213)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import ROUTE_REASON_LABELS, SCAN_FINDING_LABELS

ROUTE_REASON_LABELS.update(
    {
        "untrusted_trigger": (
            "Prompted by an outside message or document, so a person checks it first."
        ),
        "ai_free_text": "Worded by AI rather than your own template, so a person reads it first.",
        "no_gate": "This can't run on its own yet: it hasn't earned that level.",
    }
)
SCAN_FINDING_LABELS.update(
    {
        "untrusted_trigger": "Prompted by an outside message or document",
        "ai_free_text": "Worded by AI, not from your template",
    }
)
AUTONOMY_GATE_ERRORS: Final[dict[str, str]] = {
    "not_met": "This can't run on its own yet. Still missing: {missing}.",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
