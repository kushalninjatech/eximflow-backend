"""#678 shipper declarations (ADR 0710)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import DOCUMENT_TYPES
from app.core.copy.customs_invoice_and_shipper_s_letter_of import SHIPMENT_DOCUMENTS

SHIPMENT_DOCUMENTS.update(
    {
        "packing_material_required": "Set the shipment's packing material (wood treated to ISPM 15,"
        " or no wood) before drafting the wood packaging declaration.",
        "dangerous_goods_present": "This shipment has dangerous goods, so it can't be declared"
        " non-hazardous. Use the dangerous goods declaration instead.",
    }
)
# NWPD is both statements now (no wood, or ISPM 15 wood), so its name is the wider one.
DOCUMENT_TYPES.update(
    {"NON_HAZ": "Non-hazardous cargo declaration", "NWPD": "Wood packaging declaration"}
)
