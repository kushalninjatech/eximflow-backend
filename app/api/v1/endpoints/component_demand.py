"""Component demand endpoints (ADR 0731) — thin: open demand per component with suggestions
(PO-01), a purchase order whose lines serve several sales orders, clearing a review flag, and one
sales order's procurement coverage (SO-07)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, status

from app.api.deps import get_component_demand_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.component_demand import (
    DemandPage,
    DemandPurchaseOrderCreate,
    DemandPurchaseOrderResult,
    DemandReviewClear,
    DemandRowRead,
    SalesOrderProcurement,
)
from app.services.component_demand.service import ComponentDemandService, DemandFilters
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/purchasing", tags=["purchasing"])
orders_router = APIRouter(prefix="/orders", tags=["orders"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
Limit = Annotated[int | None, Query(ge=1, le=200, description="Components per page.")]
IdemKey = Annotated[str | None, Header()]


@router.get(
    "/demand",
    response_model=DemandPage,
    dependencies=READ,
    summary="Open component demand per component, net of stock and open purchase orders",
    openapi_extra=screens("PO-01"),
)
async def list_demand(
    component_product_id: uuid.UUID | None = None,
    sales_order_id: uuid.UUID | None = None,
    needs_review: bool | None = None,
    include_covered: bool = False,
    cursor: str | None = None,
    limit: Limit = None,
    service: ComponentDemandService = Depends(get_component_demand_service),
) -> DemandPage:
    return await service.open_demand(
        DemandFilters(
            component_product_id=component_product_id,
            sales_order_id=sales_order_id,
            needs_review=needs_review,
            include_covered=include_covered,
        ),
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/demand/purchase-orders",
    response_model=DemandPurchaseOrderResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Raise a draft purchase order whose lines serve component demand of several orders",
    openapi_extra=screens("PO-01"),
)
async def create_demand_purchase_order(
    body: DemandPurchaseOrderCreate,
    request: Request,
    idempotency_key: IdemKey = None,
    service: ComponentDemandService = Depends(get_component_demand_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> DemandPurchaseOrderResult:
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create_purchase_order(body),
        model=DemandPurchaseOrderResult,
    )


@router.post(
    "/demand/{component_demand_id}/review",
    response_model=DemandRowRead,
    dependencies=WRITE,
    summary="Clear a demand row's review flag (its BOM or order changed after confirmation)",
    openapi_extra=screens("PO-01"),
)
async def clear_demand_review(
    component_demand_id: uuid.UUID,
    body: DemandReviewClear | None = None,
    service: ComponentDemandService = Depends(get_component_demand_service),
) -> DemandRowRead:
    return await service.clear_review(component_demand_id, body or DemandReviewClear())


@orders_router.get(
    "/sales-orders/{sales_order_id}/procurement",
    response_model=SalesOrderProcurement,
    dependencies=READ,
    summary="A sales order's component demand and its procurement coverage",
    openapi_extra=screens("SO-07"),
)
async def sales_order_procurement(
    sales_order_id: uuid.UUID,
    service: ComponentDemandService = Depends(get_component_demand_service),
) -> SalesOrderProcurement:
    return await service.procurement(sales_order_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1760
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ((1770, orders_router),)
