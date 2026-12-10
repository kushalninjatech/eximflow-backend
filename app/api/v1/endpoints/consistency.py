"""The consistency view of a shipment's documents (DOC-09, ADR 0125) — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends

from app.api.deps import get_consistency_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.consistency import ConsistencyRead
from app.services.consistency_service import ConsistencyService

router = APIRouter(tags=["document checks"])


@router.get(
    "/shipments/{shipment_id}/consistency",
    response_model=ConsistencyRead,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    openapi_extra=screens("DOC-09"),
    summary="Consistency view of the shipment's documents",
)
async def get_shipment_consistency(
    shipment_id: uuid.UUID,
    service: Annotated[ConsistencyService, Depends(get_consistency_service)],
) -> ConsistencyRead:
    """Invoice, packing list, bill of lading, letter of credit and export declaration side by
    side, field by field, with every mismatch the document check finds (deterministic: works with
    AI turned off). Computed when asked; nothing is recorded — run the document check
    (`POST /shipments/{id}/check-runs`) to record the findings and decide them."""
    return await service.view(shipment_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 430
