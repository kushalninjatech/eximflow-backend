"""What is waiting for the signed-in person (SH-01 sidebar, SH-02 phone bar)."""

from __future__ import annotations

from enum import Enum
from typing import Final

from fastapi import APIRouter, Depends

from app.api.deps import get_nav_count_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.nav_counts import NavCountsRead
from app.services.nav_count_service import NavCountService

router = APIRouter()
WS: list[str | Enum] = ["workspace"]


@router.get(
    "/me/nav-counts",
    response_model=NavCountsRead,
    summary="Count my waiting work",
    tags=WS,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    openapi_extra=screens("SH-01", "SH-02"),
)
async def get_my_nav_counts(
    service: NavCountService = Depends(get_nav_count_service),
) -> NavCountsRead:
    """Pending approvals, unread conversations and my open tasks, each as its list shows them."""
    return await service.counts()


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1060
