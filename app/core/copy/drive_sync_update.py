"""#980 drive sync: turn keep in sync on or off without proposing a save."""

from __future__ import annotations

from app.core.copy.base import EVENT_LINES
from app.core.copy.drives import DRIVES

DRIVES.update(
    {
        "sync_not_found": "We couldn't find that drive folder for this shipment.",
        "sync_updated": "{ref}: keep in sync turned {state}",
        "state_on": "on",
        "state_off": "off",
    }
)
EVENT_LINES.update({"drive.sync_updated": "Keep in sync turned {state}"})


# Each copy module wraps its own groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
