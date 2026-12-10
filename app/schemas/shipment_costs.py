"""What a shipment cost: per cost category, the amount it was costed at (the quotation's cost
sheet) and the amount service and goods bills actually charged it, in the bill's currency and in
the workspace's base currency (ADR 0371). Read-only; amounts are strings with 4 decimals."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

from app.schemas.common import Decimal4
from app.schemas.shipment_execution import MoneyAmount

ShipmentCostCategory = Literal[
    "product_cost",
    "freight",
    "customs_broker",
    "transport",
    "inspection",
    "bank_charges",
    "insurance",
    "port",
    "other",
]


class ShipmentCostItemRead(BaseModel):
    # "<category>" for a costed-only row, "<vendor_bill_line_id>" for a billed row.
    id: str
    category: ShipmentCostCategory
    category_label: str
    description: str
    costed: MoneyAmount | None
    actual: MoneyAmount | None
    # 1 of the item's currency = fx_rate of the base currency; null when no rate was recorded.
    fx_rate: str | None
    party_name: str | None
    # The bill's reference ("VB/26-27/0012"), or the quotation's for a costed row.
    source_ref: str | None
    vendor_bill_id: uuid.UUID | None


class ShipmentCostTotals(BaseModel):
    costed_base: Decimal4 | None
    actual_base: Decimal4 | None


class ShipmentCostsRead(BaseModel):
    shipment_id: uuid.UUID
    # False when the caller may not see costs: every money field is null.
    visible: bool
    base_currency: str
    # The shipment value's currency to base, for the margin; null without a value or a rate.
    value_fx_rate: str | None
    # An item (or the shipment's value) had no rate within 30 days; it is left out of the totals.
    unconverted: bool
    items: list[ShipmentCostItemRead]
    totals: ShipmentCostTotals
