"""Problem codes of splitting and merging shipments (SHP-17, ADR 0351, #972).

Raise sites: `app/services/shipments/coordinator.py` (`split`, `merge`, `_ensure_splittable`,
`_ensure_unpacked`, `_ensure_unreserved`, `_split_quantity_invalid`); the enum values come from
`app/services/shipments/split_merge.py`. Example ids are fixed so the export stays byte-stable.
"""

from __future__ import annotations

from typing import Final

from app.core.problem_codes import ProblemCode

SHIPMENT_ID: Final = "01937000-0000-7000-8000-000000000001"
OTHER_SHIPMENT_ID: Final = "01937000-0000-7000-8000-000000000002"
LINE_ID: Final = "01937000-0000-7000-8000-000000000011"
CONTAINER_ID: Final = "01937000-0000-7000-8000-000000000021"

SHIPMENT_NOT_SPLITTABLE: Final = ProblemCode(
    "shipment_not_splittable",
    409,
    "The shipment is closed, has sailed or has an issued document.",
    {"reason": "sailed", "shipment_id": SHIPMENT_ID},
)
LINE_PACKED: Final = ProblemCode(
    "line_packed",
    409,
    "A line to move is in a container or on the packing list.",
    {"line_id": LINE_ID, "line_no": 2, "container_ids": [CONTAINER_ID]},
)
LINE_RESERVED: Final = ProblemCode(
    "line_reserved",
    409,
    "A line to move still has a lot allocation or an export licence drawdown.",
    {
        "shipment_id": SHIPMENT_ID,
        "line_id": LINE_ID,
        "line_no": 2,
        "kinds": ["lot_allocation"],
    },
)
SPLIT_QUANTITY_INVALID: Final = ProblemCode(
    "split_quantity_invalid",
    422,
    "A quantity to move is not above zero, above the line's, too precise, or a line is unknown "
    "or repeated.",
    {"problem": "above_line", "line_id": LINE_ID, "line_no": 2},
)
SPLIT_TAKES_EVERYTHING: Final = ProblemCode(
    "split_takes_everything",
    422,
    "The split would move every line in full; leave something on the source.",
)
MERGE_SOURCE_NOT_PLANNING: Final = ProblemCode(
    "merge_source_not_planning",
    409,
    "A shipment to merge is no longer in planning (or is closed or cancelled).",
    {"shipment_id": OTHER_SHIPMENT_ID, "status": "open", "ops_state": "booked"},
)
MERGE_INCOMPATIBLE: Final = ProblemCode(
    "merge_incompatible",
    409,
    "The shipments differ in customer, consignee, direction, currency, Incoterm or entity.",
    {"fields": ["incoterm"]},
)
MERGE_HAS_CHILDREN: Final = ProblemCode(
    "merge_has_children",
    409,
    "A shipment to merge still has bookings, containers, documents, open tasks or licence "
    "drawdowns.",
    {"shipment_id": OTHER_SHIPMENT_ID, "kinds": ["booking"]},
)
