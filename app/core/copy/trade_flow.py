"""#38 trade flow (ADR 0301)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

TRADE_FLOW: Final[dict[str, str]] = {
    "countries": (
        "For this trade flow the origin and destination must be outside your home country."
    ),
    "locked": "The trade flow can't change once a customs declaration exists.",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
