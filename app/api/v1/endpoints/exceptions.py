"""Exceptions across all shipments (the recovery screen) — thin: validate, call the service.

Read-only. Planning and choosing stay on the per-shipment routes. Options carry our freight
costs, so reading them needs cost access like the per-shipment list.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_exception_planner_service, require, require_cost_access
from app.api.screens import screens
from app.core.permissions import Permission
from app.core.tracking_constants import ExceptionStatus
from app.schemas.tracking import ShipmentExceptionPage
from app.services.exception_planner_service import ExceptionPlannerService

router = APIRouter(prefix="/exceptions", tags=["tracking"])

COSTS = [Depends(require(Permission.TRADE_READ)), Depends(require_cost_access)]

Planner = Annotated[ExceptionPlannerService, Depends(get_exception_planner_service)]


@router.get(
    "",
    operation_id="list_all_exceptions",
    response_model=ShipmentExceptionPage,
    dependencies=COSTS,
    openapi_extra=screens("AIA-07"),
)
async def list_all_exceptions(
    service: Planner,
    status: ExceptionStatus | None = None,
    shipment_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> ShipmentExceptionPage:
    """Open, resolved and dismissed exceptions with their recovery options, newest first."""
    return await service.list_all(
        status=status, shipment_id=shipment_id, cursor=cursor, limit=limit
    )


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1200
