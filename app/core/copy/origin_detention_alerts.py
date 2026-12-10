"""#259 origin detention alerts (selected by free_time_kind)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

TRACKING_ALERTS_ORIGIN: Final[dict[str, str]] = {
    "free_days_expiring": "{ref}: free time at origin ends in {hours} h",
    "free_days_expired": "{ref}: free time at origin has ended — charges are accruing",
}

TRACKING_ALERT_DETAILS_ORIGIN: Final[dict[str, str]] = {
    "free_days_expiring": "Container {container}: free time ends {at} UTC. Gate the laden container"
    " in at the port before then.",
    "free_days_expired": "Container {container}: free time ended {at} UTC. Gate the laden"
    " container in at the port to stop the charges.",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
