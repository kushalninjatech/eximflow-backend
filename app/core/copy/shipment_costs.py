"""#216 shipment costs (ADR 0371)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

SHIPMENT_COST_LABELS: Final[dict[str, str]] = {
    "product_cost": "Goods",
    "freight": "Freight",
    "customs_broker": "Customs broker",
    "transport": "Inland transport",
    "inspection": "Inspection",
    "bank_charges": "Bank charges",
    "insurance": "Insurance premium",
    "port": "Port charges",
    "other": "Other",
}
SHIPMENT_COSTS: Final[dict[str, str]] = {
    "goods": "Goods ({po_ref})",
    "costed": "Costed in {quotation_ref}",
}
