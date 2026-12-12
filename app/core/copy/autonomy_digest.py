"""#589 autonomy digest

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import ACTIVITY, TIMER_KIND_LABELS

ACTIVITY["autonomy_digest_ready"] = "Summary of what ran on its own: {count}"
AUTONOMY_DIGEST: Final[dict[str, str]] = {
    "line": "Done for you: {count} actions since the last digest",
    "line_one": "Done for you: 1 action since the last digest",
}
TIMER_KIND_LABELS.update({"autonomy.digest": "the summary of what ran on its own"})
