"""#411 desk item states

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

DESK_ITEM_STATE_LABELS: Final[dict[str, str]] = {
    "done": "Done",
    "waiting_for_you": "Waiting for you",
    "scheduled": "Scheduled",
    "in_progress": "In progress",
    "blocked": "Blocked",
    "open": "Open",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
