"""Profit per shipment and per sales order: costed against actual, in the workspace's base currency
(ADR 0371 "Profit"). Read only."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends

from app.api.deps import get_margin_service, require_any
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.margin import MarginRead
from app.services.margin_service import MarginService

router = APIRouter()

READ = [Depends(require_any(Permission.TRADE_READ, Permission.FINANCE_READ))]

Margins = Annotated[MarginService, Depends(get_margin_service)]

_DESCRIPTION = (
    "Revenue, each cost category, bank charges, realised exchange gain or loss and export"
    " incentives, costed (at quotation) against actual (invoices, bills, receipts, incentive"
    " claims), with the margin and margin % in the workspace's base currency. `provisional` is"
    " true while bills, receipts or incentives are still to come. Callers who may not see margins"
    " get `amounts_visible: false` and no amounts."
)


@router.get(
    "/shipments/{shipment_id}/margin",
    response_model=MarginRead,
    dependencies=READ,
    operation_id="get_shipment_margin",
    tags=["shipments"],
    summary="Profit of a shipment, costed against actual",
    description=_DESCRIPTION,
    openapi_extra=screens("MRG-01", "SHP-03i"),
)
async def get_shipment_margin(shipment_id: uuid.UUID, service: Margins) -> MarginRead:
    return await service.shipment(shipment_id)


@router.get(
    "/orders/sales-orders/{sales_order_id}/margin",
    response_model=MarginRead,
    dependencies=READ,
    operation_id="get_sales_order_margin",
    tags=["orders"],
    summary="Profit of a sales order, costed against actual",
    description=_DESCRIPTION
    + " The order's margin is the sum of its shipments' plus what no shipment carries yet.",
    openapi_extra=screens("MRG-01", "SO-02f"),
)
async def get_sales_order_margin(sales_order_id: uuid.UUID, service: Margins) -> MarginRead:
    return await service.sales_order(sales_order_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1790
