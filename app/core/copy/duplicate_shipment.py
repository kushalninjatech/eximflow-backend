"""#210 duplicate shipment

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import SHIPMENT, SHIPMENT_EVENTS

SHIPMENT_EVENTS.update({"shipment.duplicated": "Shipment duplicated from another shipment"})
SHIPMENT.update(
    {
        "duplicate_customer_archived": (
            "The customer of this shipment is archived, so it can't be copied. Restore the "
            "customer first."
        )
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
