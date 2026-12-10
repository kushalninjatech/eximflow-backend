"""Duplicate a shipment (SHP-22). Thin: the service does the work."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, get_shipment_duplicate_service, require
from app.api.screens import screens
from app.core.http import etag_for
from app.core.permissions import Permission
from app.schemas.shipment_duplicate import ShipmentDuplicateRequest, ShipmentDuplicateResult
from app.services.idempotency_service import IdempotencyService
from app.services.shipment_duplicate_service import ShipmentDuplicateService

router = APIRouter(prefix="/shipments", tags=["shipments"])

Service = Annotated[ShipmentDuplicateService, Depends(get_shipment_duplicate_service)]


@router.post(
    "/{shipment_id}/duplicate",
    operation_id="duplicate_shipment",
    response_model=ShipmentDuplicateResult,
    status_code=status.HTTP_201_CREATED,
    summary="Duplicate a shipment as a new planning shipment",
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    openapi_extra=screens("SHP-17", "SHP-22"),
)
async def duplicate_shipment(
    shipment_id: uuid.UUID,
    body: ShipmentDuplicateRequest,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ShipmentDuplicateResult:
    """Copy the parties, route and (optionally) cargo lines of a shipment into a new one.
    Never copies bookings, containers, documents, tasks or the sales order link. Archived
    parties or products are left out and listed in `skipped`."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.duplicate(shipment_id, body),
        model=ShipmentDuplicateResult,
    )
    response.headers["ETag"] = etag_for(result.shipment.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1220
