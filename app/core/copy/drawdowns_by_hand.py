"""#510 drawdowns by hand (ADR 0455 §5)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

EXPORT_LICENCE_DRAWDOWNS: Final[dict[str, str]] = {
    "reverse_forbidden": "Only someone who can decide approvals can give a drawdown back.",
    "drawdown_not_found": "This licence has no such drawdown.",
    "already_reversed": "This drawdown was already given back.",
    "amount_required": "Enter the value or the quantity the shipment used.",
    "value_not_tracked": "This licence has no value cap, so record a quantity instead.",
    "quantity_not_tracked": "This licence has no quantity cap, so record a value instead.",
    "shipment_invalid": "Choose an export shipment of the entity that holds this licence.",
    "line_invalid": "That line isn't on this shipment.",
    "given_back": "Drawdown of licence {number} for {ref} given back: {reason}",
    "recorded_by_hand": "Drawdown of licence {number} for {ref} recorded by hand: {note}",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
