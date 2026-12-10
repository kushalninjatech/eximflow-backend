"""The container load plan of a shipment (SHP-03e, ADR 0356): computed on read."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends

from app.api.deps import get_load_plan_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.load_plan import LoadPlanRead
from app.services.load_plan_service import LoadPlanService

router = APIRouter(prefix="/shipments", tags=["shipments"])


@router.get(
    "/{shipment_id}/load-plan",
    operation_id="get_load_plan",
    response_model=LoadPlanRead,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="Container load plan",
    description=(
        "Per container the packages, gross weight and volume of the packing list against the"
        " container type's typical payload and volume, with warnings (over or near payload, over"
        " volume, unassigned packages, missing dimensions, mixed dangerous-goods classes)."
        " Computed on read; capacities are typical, never exact."
    ),
    openapi_extra=screens("SHP-03e"),
)
async def get_load_plan(
    shipment_id: uuid.UUID,
    service: Annotated[LoadPlanService, Depends(get_load_plan_service)],
) -> LoadPlanRead:
    return await service.get(shipment_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1270
