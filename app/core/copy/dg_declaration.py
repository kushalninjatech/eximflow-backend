"""#220 dg declaration (ADR 0352)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

DG_DECLARATION: Final[dict[str, str]] = {
    "no_dg_lines": (
        "This shipment has no dangerous goods line. Add a line for a product marked as"
        " dangerous goods, with its DG details, first."
    ),
    "incomplete": (
        "The DG declaration isn't complete yet: fill in {fields} before generating the"
        " dangerous goods declaration."
    ),
    "line_unknown": "Line {line_id} isn't a dangerous goods line of this shipment.",
    "revision_reason_required": (
        "This DG declaration is final. Give a reason of at least 5 characters to change it."
    ),
    "line_invalid": "Line {line_no}: {problem}.",
    "unit_unknown": "the net quantity unit must be a unit of mass or volume, like KGM or LTR",
    "quantity_without_unit": "give the unit of the net quantity",
    "unit_without_quantity": "give the net quantity for its unit",
    "audit_updated": "DG declaration changed: {fields}",
    "audit_reopened": "DG declaration reopened: {reason}",
    "audit_finalized": "DG declaration final with {name}",
}
DG_DECLARATION_FIELD_LABELS: Final[dict[str, str]] = {
    "emergency_contact_name": "24-hour emergency contact",
    "emergency_contact_phone": "Emergency telephone",
    "signatory_name": "Name of the person signing",
    "signatory_position": "Position of the person signing",
    "place_of_signing": "Place of signing",
    "packing_certificate_name": "Person responsible for packing the container",
    "additional_information": "Additional information",
    "technical_name": "Technical name",
    "limited_quantity": "Limited quantity",
    "net_quantity": "Net quantity",
    "net_quantity_unit": "Net quantity unit",
    "status": "Status",
}
EVENT_LINES.update({"shipment.dg_declaration_updated": "{ref}: DG declaration changed"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
