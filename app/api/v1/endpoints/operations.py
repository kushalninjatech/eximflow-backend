"""Operations screen (ADR 0042). Thin."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from app.api.deps import get_operations_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.operations import OperationsSummary
from app.services.operations_service import OperationsService

router = APIRouter(prefix="/operations", tags=["operations"])


@router.get(
    "/summary",
    response_model=OperationsSummary,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    openapi_extra=screens("HOM-01", "HOM-02"),
)
async def operations_summary(
    service: Annotated[OperationsService, Depends(get_operations_service)],
    since: Annotated[AwareDatetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> OperationsSummary:
    """Decisions waiting, overnight activity, at-risk shipments, next cut-offs, documents,
    receivables (amounts for finance) and the latest work done by automations."""
    return await service.summary(since=since, limit=limit)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 250
