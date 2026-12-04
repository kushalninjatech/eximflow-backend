"""Supplier RFQs (RFQ-01): ask several suppliers for a price on one product and quantity, record
their quotes, compare, award. Amounts and quantities are strings on the wire (never JSON floats).

Shapes follow the frontend's `Rfq`, `RfqQuote`, `RfqCreate` and `RfqQuoteIn`. A price and a currency
are checked by the service so the answer carries the ticket's error codes (`amount_positive`,
`unknown_currency`) rather than a generic schema error.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.order_constants import IncotermCode, SupplierRfqStatus
from app.schemas.common import Decimal4, DecimalIn, StrictModel, UnitCode
from app.schemas.money import Notes, Reason

Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
# Any decimal: the service answers a price that is not above zero with 422 `amount_positive`.
Price = Annotated[DecimalIn, Field(max_digits=18, decimal_places=4)]
# Any three-letter-ish text: the service answers a code ISO 4217 doesn't know with 422
# `unknown_currency`.
CurrencyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8)]
SupplierIds = Annotated[list[uuid.UUID], Field(min_length=1, max_length=20)]


class SupplierRfqCreate(StrictModel):
    product_id: uuid.UUID
    quantity: Quantity
    unit: UnitCode
    needed_by: date | None = None
    supplier_ids: SupplierIds
    # Create and send in one call (what the screen does).
    send: bool = False


class SupplierRfqUpdate(StrictModel):
    """A draft's fields; only what is sent changes."""

    product_id: uuid.UUID | None = None
    quantity: Quantity | None = None
    unit: UnitCode | None = None
    needed_by: date | None = None
    supplier_ids: SupplierIds | None = None


class SupplierRfqQuoteIn(StrictModel):
    supplier_id: uuid.UUID
    unit_price: Price
    currency: CurrencyText
    lead_time_days: Annotated[int, Field(ge=0, le=3650)] | None = None
    valid_until: date | None = None
    incoterm: IncotermCode | None = None
    notes: Notes | None = None


class SupplierRfqAward(StrictModel):
    quote_id: uuid.UUID
    # Also create the draft purchase order for the winning supplier (never issued here).
    create_purchase_order: bool = False


class SupplierRfqTransition(StrictModel):
    to: Literal[SupplierRfqStatus.CANCELLED, SupplierRfqStatus.CLOSED]
    reason: Reason | None = None


class SupplierRfqQuoteRead(BaseModel):
    id: uuid.UUID
    supplier_id: uuid.UUID
    # Null when the role may not see suppliers or costs (see `costs_visible` on the request).
    supplier_name: str | None
    supplier_country: str | None
    unit_price: Decimal4 | None
    currency: str
    lead_time_days: int | None
    valid_until: date | None
    incoterm: str | None
    notes: str | None
    received_at: datetime


class SupplierRfqRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ref: str
    status: SupplierRfqStatus
    product_id: uuid.UUID
    sku: str
    product_name: str
    quantity: Decimal4
    unit: str
    needed_by: date | None
    supplier_ids: list[uuid.UUID]
    # Oldest first (the order they were received).
    quotes: list[SupplierRfqQuoteRead]
    awarded_quote_id: uuid.UUID | None
    purchase_order_id: uuid.UUID | None
    status_reason: str | None
    entity_id: uuid.UUID | None = None
    created_at: datetime
    version: int
    costs_visible: bool = True
    suppliers_visible: bool = True


@dataclass(frozen=True)
class SupplierRfqFilter:
    status: SupplierRfqStatus | None = None
    product_id: uuid.UUID | None = None
    q: str | None = None
