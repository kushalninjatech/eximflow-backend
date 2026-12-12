"""Profit of a shipment or a sales order (ADR 0371 "Profit"): revenue, each cost category, bank
charges, realised FX and incentives, costed against actual, in the workspace's base currency.
Read-only. Amounts are strings with 4 decimals, percentages strings with 2."""

from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, PlainSerializer

from app.schemas.common import Decimal4

MarginLineKey = Literal[
    "revenue",
    "product_cost",
    "freight",
    "customs_broker",
    "inland",
    "insurance",
    "inspection",
    "bank_charges",
    "fx",
    "incentives",
    "other",
]

_PCT = Decimal("0.01")


def _fixed2(value: Decimal) -> str:
    return format(value.quantize(_PCT, rounding=ROUND_HALF_UP), "f")


Decimal2 = Annotated[Decimal, PlainSerializer(_fixed2, return_type=str, when_used="json")]


class MarginLineRead(BaseModel):
    key: MarginLineKey
    label: str
    # `fx` is income for a gain and cost for a loss; the amounts are positive either way.
    kind: Literal["income", "cost"]
    costed: Decimal4 | None
    actual: Decimal4 | None


class MarginRead(BaseModel):
    subject_type: Literal["shipment", "sales_order"]
    subject_id: uuid.UUID
    shipment_id: uuid.UUID | None
    # The workspace's base currency; every amount is in it.
    currency: str
    lines: list[MarginLineRead]
    costed_margin: Decimal4 | None
    actual_margin: Decimal4 | None
    costed_margin_pct: Decimal2 | None
    actual_margin_pct: Decimal2 | None
    # False when the caller may not see margins (or the costs behind them): money is null.
    amounts_visible: bool
    # Bills, receipts or incentives are still to come; the actual margin may move.
    provisional: bool
    provisional_reasons: list[str]
    # An amount had no rate within 30 days; it is left out of the totals.
    unconverted: bool
