"""#37 getting started

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import SETUP

SETUP.update(
    {
        "getting_started_first_quote": "Send your first quotation",
        "getting_started_first_shipment": "Create your first shipment",
        "getting_started_first_document": "Generate your first document",
        "getting_started_invite_team": "Invite your team",
        "getting_started_dismissed": "Getting-started checklist dismissed",
        "getting_started_restored": "Getting-started checklist restored",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
