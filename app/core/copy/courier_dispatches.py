"""#300 courier dispatches

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

COURIER_DISPATCHES: Final[dict[str, str]] = {
    "not_found": "Courier dispatch not found.",
    "archived": "This courier dispatch is archived. Restore it before changing it.",
    "shipment_not_found": "We couldn't find that shipment, or it's archived.",
    "set_foreign": "That document set isn't a live document set of this shipment.",
    "document_foreign": (
        "Every document on a dispatch must be a live document of the dispatch's shipment. "
        "{count} of them aren't."
    ),
    "courier_name_required": "Enter the courier's name when the courier is Other.",
    "recipient_not_found": "We couldn't find that recipient among your active parties.",
    "recipient_name_required": "Enter the recipient's name, or choose a party.",
    "transition_invalid": "A dispatch can't go from {current} to {target}.",
    "sent_at_not_allowed": "Mark the dispatch as sent before giving a sent time.",
    "delivered_at_not_allowed": "Mark the dispatch as delivered or returned first.",
    "delivered_before_sent": "The delivery can't be before the dispatch was sent.",
    "created": "Recorded courier dispatch {awb} ({courier})",
    "updated": "Updated courier dispatch {awb}",
    "archived_audit": "Archived courier dispatch {awb}",
}
COURIER_NAMES: Final[dict[str, str]] = {
    "dhl": "DHL",
    "fedex": "FedEx",
    "ups": "UPS",
    "aramex": "Aramex",
    "tnt": "TNT",
    "bluedart": "Blue Dart",
    "other": "Other",
}
SUBJECT_LABELS.update({"courier_dispatch": "Courier dispatch"})
EVENT_LINES.update(
    {
        "courier_dispatch.created": "Courier dispatch {awb} recorded",
        "courier_dispatch.updated": "Courier dispatch {awb} changed",
        "courier_dispatch.sent": "Courier dispatch {awb} sent",
        "courier_dispatch.delivered": "Courier dispatch {awb} delivered",
        "courier_dispatch.returned": "Courier dispatch {awb} returned",
        "courier_dispatch.archived": "Courier dispatch {awb} archived",
    }
)
