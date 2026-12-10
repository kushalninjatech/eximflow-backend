"""#36 access requests

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import NOTIFICATION_KIND_LABELS, NOTIFICATION_TEXT

NOTIFICATION_KIND_LABELS["access_request"] = "Requests for access"
NOTIFICATION_TEXT["access_request"] = {
    "title": "{requester} asked for access",
    "body": "{what}: {message}",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
