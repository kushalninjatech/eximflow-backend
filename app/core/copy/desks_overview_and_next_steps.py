"""#67 desks overview and next steps

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

DESK_OVERVIEW: Final[dict[str, str]] = {
    "not_available": "Not available yet.",
    "record_not_found": "We couldn't find that record.",
    "desk_not_found": "There's no desk by that name.",
}
