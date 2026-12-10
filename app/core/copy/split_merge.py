"""#199 split merge (ADR 0351)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SHIPMENT, SHIPMENT_EVENTS

SHIPMENT_EVENTS.update(
    {
        "shipment.split": "Shipment split",
        "shipment.merged": "Shipments merged",
    }
)
SHIPMENT.update(
    {
        "not_splittable_closed": (
            "Shipment {ref} is closed or cancelled, so it can't be split or merged."
        ),
        "not_splittable_sailed": (
            "Shipment {ref} is past cargo ready, so it can't be split or merged any more."
        ),
        "not_splittable_final_document": (
            "Shipment {ref} has a finalised document, so it can't be split or merged any more."
        ),
        "line_packed": (
            "Line {line_no} is packed (in a container or on the packing list). Unpack it first."
        ),
        "split_quantity_not_positive": "Move a quantity above zero.",
        "split_quantity_above_line": "You can't move more than the line holds.",
        "split_quantity_precision": "The quantity has more decimals than its unit allows.",
        "split_quantity_packages": (
            "The number of packages must be a whole number from 0 to the line's packages."
        ),
        "split_quantity_unknown_line": "One of the lines isn't on this shipment.",
        "split_quantity_duplicate_line": "List each line once.",
        "split_takes_everything": (
            "That would move every line. Leave at least part of one line on this shipment."
        ),
        "merge_incompatible": "These shipments can't be merged: their {fields} differ.",
        "merge_source_not_planning": (
            "Shipment {ref} is past planning or no longer open, so it can't be merged into another."
        ),
        "merge_has_children": (
            "Shipment {ref} still has {kinds}, which would stay behind. Remove them first."
        ),
        "line_reserved": "Line {line_no} still has {kinds}. Release or reverse it first.",
        "merged_into": "Merged into {ref}: {reason}",
        "split_created": "Created shipment {ref}, split from {source}",
        "split_audit": "{ref}: lines split off to {created}",
        "merge_audit": "{ref}: merged {refs}",
    }
)
SPLIT_MERGE_FIELD_LABELS: Final[dict[str, str]] = {
    "customer": "customer",
    "consignee": "consignee",
    "trade_direction": "trade direction",
    "currency": "currency",
    "incoterm": "Incoterm",
    "entity": "legal entity",
}
SPLIT_MERGE_CHILD_LABELS: Final[dict[str, str]] = {
    "booking": "a booking",
    "container": "containers",
    "document": "documents",
    "task": "open tasks",
    "licence_drawdown": "export licence drawdowns",
}
SPLIT_MERGE_RESERVATION_LABELS: Final[dict[str, str]] = {
    "lot_allocation": "stock reserved from a lot",
    "licence_drawdown": "an export licence drawdown",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
