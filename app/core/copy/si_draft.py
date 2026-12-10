"""#233 si draft (ADR 0353)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

SI_DRAFT: Final[dict[str, str]] = {
    "invalid": "{field}: {problem}.",
    "empty": "can't be empty",
    "too_long": "is longer than {limit} characters",
    "one_line": "must be on one line",
    "characters": "has characters that can't be printed",
    "count": "must be a whole number from 0 to 9",
    "audit_updated": "Shipping instructions changed: {fields}",
}
SI_FIELD_LABELS: Final[dict[str, str]] = {
    "shipper": "Shipper",
    "consignee": "Consignee",
    "notify": "Notify party",
    "also_notify": "Also notify",
    "transport_document_type": "Transport document",
    "bl_form": "B/L form",
    "originals_count": "Originals",
    "copies_count": "Copies",
    "freight_terms": "Freight",
    "freight_payable_at": "Freight payable at",
    "place_of_receipt": "Place of receipt",
    "place_of_delivery": "Place of delivery",
    "shipping_marks": "Shipping marks",
    "lc_clauses": "LC clauses",
    "special_instructions": "Special instructions",
}
EVENT_LINES.update({"shipment.si_updated": "{ref}: shipping instructions changed"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
