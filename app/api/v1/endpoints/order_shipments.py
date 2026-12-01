"""Create a shipment from a sales order (orders -> shipments, ADR 0041). Thin."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, get_shipment_from_order_service, require
from app.core.http import etag_for
from app.core.permissions import Permission
from app.schemas.shipment import ShipmentRead
from app.schemas.shipment_requirement import ShipmentFromOrder
from app.services.idempotency_service import IdempotencyService
from app.services.shipment_order_service import ShipmentFromOrderService

router = APIRouter(tags=["shipments"])


@router.post(
    "/sales-orders/{sales_order_id}/shipments",
    response_model=ShipmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
)
async def create_shipment_from_order(
    sales_order_id: uuid.UUID,
    body: ShipmentFromOrder,
    request: Request,
    response: Response,
    service: Annotated[ShipmentFromOrderService, Depends(get_shipment_from_order_service)],
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ShipmentRead:
    shipment = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(sales_order_id, body),
        model=ShipmentRead,
    )
    response.headers["ETag"] = etag_for(shipment.version)
    return shipment
