"""#646 customs invoice and shipper's letter of instruction (ADR 0710)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import DOCUMENT_TYPES

SHIPMENT_DOCUMENTS: Final[dict[str, str]] = {
    "forwarder_required": "Add the freight forwarder (or the booking's carrier) to the shipment"
    " before drafting the shipper's letter of instruction.",
}
DOCUMENT_TYPES.update({"CUSTOMS_INV": "Customs invoice", "SLI": "Shipper's letter of instruction"})
