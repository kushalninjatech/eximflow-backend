"""#223 margin (ADR 0371 "Profit")

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

MARGIN_LINE_LABELS: Final[dict[str, str]] = {
    "revenue": "Revenue",
    "product_cost": "Goods",
    "freight": "Freight",
    "customs_broker": "Customs broker",
    "inland": "Inland transport",
    "insurance": "Insurance premium",
    "inspection": "Inspection",
    "bank_charges": "Bank charges",
    "fx": "Exchange gain or loss",
    "incentives": "Export incentives",
    "other": "Other costs",
}
MARGIN_PROVISIONAL_REASONS: Final[dict[str, str]] = {
    "money_track_open": "The money for this shipment is not fully received yet.",
    "invoice_unpaid": "An invoice is unpaid or only partly paid.",
    "incentive_not_credited": "An export incentive is claimed but not credited yet.",
    "actual_missing": "A costed category has no bill yet.",
}
