"""Next steps on a shipment, invoice or enquiry (screen AI-10; ADR 0211).

The desks' deterministic open items: no model call, so it is the manual twin and works with AI
off. Each route needs the read permission of its record kind. Thin: validate, call the service.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends

from app.api.deps import get_next_steps_service, require
from app.api.screens import screens
from app.core.desk_constants import DeskKey
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.schemas.auth import CurrentUser
from app.schemas.desk import NextStepsRead
from app.services.next_steps_service import NextStepsService

router = APIRouter(tags=["desks"])

TRADE = require(Permission.TRADE_READ)
FINANCE = require(Permission.FINANCE_READ)
Service = Annotated[NextStepsService, Depends(get_next_steps_service)]


@router.get(
    "/shipments/{shipment_id}/next-steps",
    response_model=NextStepsRead,
    summary="Next steps on a shipment",
    openapi_extra=screens("AI-10"),
)
async def get_shipment_next_steps(
    shipment_id: uuid.UUID,
    service: Service,
    _: CurrentUser = Depends(TRADE),
    desk: DeskKey | None = None,
) -> NextStepsRead:
    return await service.for_record(SubjectType.SHIPMENT, shipment_id, desk=desk)


@router.get(
    "/invoices/{invoice_id}/next-steps",
    response_model=NextStepsRead,
    summary="Next steps on an invoice",
    openapi_extra=screens("AI-10"),
)
async def get_invoice_next_steps(
    invoice_id: uuid.UUID,
    service: Service,
    _: CurrentUser = Depends(FINANCE),
    desk: DeskKey | None = None,
) -> NextStepsRead:
    return await service.for_record(SubjectType.INVOICE, invoice_id, desk=desk)


@router.get(
    "/orders/requirements/{requirement_id}/next-steps",
    response_model=NextStepsRead,
    summary="Next steps on an enquiry",
    openapi_extra=screens("AI-10"),
)
async def get_requirement_next_steps(
    requirement_id: uuid.UUID,
    service: Service,
    _: CurrentUser = Depends(TRADE),
    desk: DeskKey | None = None,
) -> NextStepsRead:
    return await service.for_record(SubjectType.REQUIREMENT, requirement_id, desk=desk)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1600
