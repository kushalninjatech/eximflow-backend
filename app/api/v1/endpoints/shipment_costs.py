"""What a shipment cost: costed (the quotation's cost sheet) against actual (bills allocated to
it), per cost category, in the workspace's base currency (ADR 0371). Read only."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends

from app.api.deps import get_shipment_costs_service, require_any
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.shipment_costs import ShipmentCostsRead
from app.services.shipment_costs_service import ShipmentCostsService

router = APIRouter(prefix="/shipments/{shipment_id}/costs", tags=["shipments"])

READ = [Depends(require_any(Permission.TRADE_READ, Permission.FINANCE_READ))]


@router.get(
    "",
    response_model=ShipmentCostsRead,
    dependencies=READ,
    operation_id="get_shipment_costs",
    summary="Costed against actual costs of a shipment",
    description=(
        "Per cost category: what the quotation's cost sheet costed the shipment at (scaled to"
        " the quantity shipped) and what service and goods bills charged it, each converted to"
        " the workspace's base currency with the newest recorded rate within 30 days. An item"
        " without a rate is listed with `fx_rate: null` and left out of the totals. Callers who"
        " may not see costs get `visible: false` and no amounts."
    ),
    openapi_extra=screens("SHP-03i", "CST-01"),
)
async def get_shipment_costs(
    shipment_id: uuid.UUID,
    service: Annotated[ShipmentCostsService, Depends(get_shipment_costs_service)],
) -> ShipmentCostsRead:
    return await service.get(shipment_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1640
