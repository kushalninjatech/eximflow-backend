"""Component demand request and response bodies (ADR 0731). Quantities are strings on the wire;
demand reads carry no prices (the PO detail renders those under the usual cost visibility)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, PlainSerializer, StringConstraints

from app.core.bom_constants import DemandReviewReason
from app.core.order_constants import IncotermCode
from app.schemas.common import Decimal4, StrictModel, UnitCode
from app.schemas.orders import Amount, Currency, Notes, PurchaseOrderDetail, Quantity, Terms

_ONE_DP = Decimal("0.1")


def _fixed1(value: Decimal) -> str:
    return format(value.quantize(_ONE_DP), "f")


Decimal1 = Annotated[Decimal, PlainSerializer(_fixed1, return_type=str, when_used="json")]
LineDescription = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]
ReviewNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class DemandRowRead(BaseModel):
    """One sales line's need of one component, in the component's unit."""

    id: uuid.UUID
    sales_order_id: uuid.UUID
    sales_order_ref: str
    # Null once an amendment removed the line.
    sales_order_line_id: uuid.UUID | None
    line_no: int | None
    product_id: uuid.UUID
    product_sku: str
    # The component this row measures, named so a screen needs no second lookup.
    component_product_id: uuid.UUID
    component_sku: str
    component_name: str
    bom_id: uuid.UUID
    bom_revision: int
    required_qty: Decimal4
    covered_qty: Decimal4
    open_qty: Decimal4
    suggested_qty: Decimal4
    unit: str
    need_by: date | None
    needs_review: bool
    review_reason: DemandReviewReason | None
    reviewed_at: datetime | None


class DemandComponentRead(BaseModel):
    """One component's open demand and supply; `suggested_qty` is what to buy net of both."""

    component_product_id: uuid.UUID
    component_sku: str
    component_name: str
    unit: str
    available: Decimal4
    on_order: Decimal4
    open_qty: Decimal4
    suggested_qty: Decimal4
    # Null when there is none, or the caller's role doesn't see suppliers.
    preferred_supplier_id: uuid.UUID | None
    rows: list[DemandRowRead]


class DemandPage(BaseModel):
    items: list[DemandComponentRead]
    next_cursor: str | None


class DemandShareIn(StrictModel):
    component_demand_id: uuid.UUID
    quantity: Quantity


class DemandPOLineIn(StrictModel):
    product_id: uuid.UUID
    quantity: Quantity
    unit: UnitCode
    unit_price: Amount | None = None
    # Default: the product's name.
    description: LineDescription | None = None
    shares: Annotated[list[DemandShareIn], Field(max_length=100)] = Field(default_factory=list)


class DemandPurchaseOrderCreate(StrictModel):
    """A draft purchase order to one supplier whose lines serve demand rows (each share stored)."""

    supplier_id: uuid.UUID
    currency: Currency
    order_date: date | None = None
    cargo_ready_date: date | None = None
    ship_to_location_id: uuid.UUID | None = None
    incoterm: IncotermCode | None = None
    payment_terms: Terms | None = None
    notes: Notes | None = None
    lines: Annotated[list[DemandPOLineIn], Field(min_length=1, max_length=50)]


class DemandShareRead(BaseModel):
    id: uuid.UUID
    purchase_order_line_id: uuid.UUID
    component_demand_id: uuid.UUID
    sales_order_id: uuid.UUID
    quantity: Decimal4


class DemandPurchaseOrderResult(BaseModel):
    purchase_order: PurchaseOrderDetail
    shares: list[DemandShareRead]


class DemandReviewClear(StrictModel):
    note: ReviewNote | None = None


class SalesOrderProcurement(BaseModel):
    """An order's component demand and how much of it purchase orders cover (SO-07)."""

    sales_order_id: uuid.UUID
    # Mean of each row's covered share, in percent, one decimal; null without demand rows.
    coverage_pct: Decimal1 | None
    rows: list[DemandRowRead]
