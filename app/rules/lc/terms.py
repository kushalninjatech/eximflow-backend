"""The LC terms document checks compare against (a typed subset of MT700)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.core.rules_constants import ShipmentTerm

UCP_DEFAULT_PRESENTATION_DAYS = 21  # UCP 600 Art. 14(c)


class LCTerms(BaseModel):
    model_config = ConfigDict(frozen=True)

    lc_number: str  # 20
    currency: str  # 32B
    amount: Decimal  # 32B
    tolerance_plus_pct: Decimal = Decimal(0)  # 39A
    tolerance_minus_pct: Decimal = Decimal(0)  # 39A
    issue_date: date | None = None  # 31C
    expiry_date: date | None = None  # 31D
    latest_shipment_date: date | None = None  # 44C
    port_of_loading: str | None = None  # 44E
    port_of_discharge: str | None = None  # 44F
    partial_shipments: ShipmentTerm | None = None  # 43P
    transhipment: ShipmentTerm | None = None  # 43T
    goods_description: str | None = None  # 45A
    presentation_days: int = UCP_DEFAULT_PRESENTATION_DAYS  # 48

    @property
    def maximum_amount(self) -> Decimal:
        return self.amount * (Decimal(100) + self.tolerance_plus_pct) / Decimal(100)
