"""Glue endpoints between modules (ADR 0041): a shipment from a sales order, a document check
of a shipment from its documents, a correction request for a mismatch. Thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_shipment_check_service,
    get_shipment_from_order_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for
from app.core.permissions import Permission
from app.schemas.approval import ProposalOutcome
from app.schemas.check import CheckRunRead
from app.schemas.shipment import ShipmentRead
from app.schemas.shipment_requirement import CorrectionRequestCreate, ShipmentFromOrder
from app.services.idempotency_service import IdempotencyService
from app.services.shipment_check_service import ShipmentCheckService
from app.services.shipment_order_service import ShipmentFromOrderService

router = APIRouter(tags=["shipments"])


@router.post(
    "/orders/sales-orders/{sales_order_id}/shipments",
    response_model=ShipmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    openapi_extra=screens("SO-06"),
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


Checks = Annotated[ShipmentCheckService, Depends(get_shipment_check_service)]


@router.post(
    "/shipments/{shipment_id}/check-runs",
    response_model=CheckRunRead,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def create_shipment_check_run(shipment_id: uuid.UUID, service: Checks) -> CheckRunRead:
    """Cross-check the shipment's current documents (and master data) and update its risk.
    Deterministic: works with AI turned off."""
    return await service.run(shipment_id)


@router.post(
    "/discrepancies/{discrepancy_id}/request-correction",
    response_model=ProposalOutcome,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    openapi_extra=screens("DOC-09", "SHP-03f"),
)
async def request_correction(
    discrepancy_id: uuid.UUID, body: CorrectionRequestCreate, service: Checks
) -> ProposalOutcome:
    """Draft a correction request for a mismatch; it waits in Approvals (never sent directly)."""
    return await service.propose_correction(discrepancy_id, body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 380
