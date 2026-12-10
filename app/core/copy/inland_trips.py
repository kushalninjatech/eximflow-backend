"""#186 inland trips (ADR 0350)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SHIPMENT_EVENTS

TRIPS: Final[dict[str, str]] = {
    "not_found": "Trip not found.",
    "transition_invalid": "A trip can't go from {current} to {target}.",
    "container_foreign": "A container on this trip isn't a live container of this shipment.",
    "cancel_reason_missing": "Say why the trip is cancelled in the notes.",
    "times_invalid": "The trip can't arrive before it departed.",
    "transporter_missing": "Name the transporter or pick one from your parties.",
    "transporter_invalid": "The transporter must be one of your parties with the trucker or"
    " freight forwarder role.",
}
SHIPMENT_EVENTS.update(
    {
        "shipment.trip_recorded": "Inland trip recorded",
        "shipment.trip_updated": "Inland trip updated",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
