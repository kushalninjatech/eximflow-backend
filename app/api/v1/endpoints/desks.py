"""Desks overview (screens AI-10, AI-11; ADR 0211): each desk's mode, cases by state, spend and
accuracy, and a desk's turns. Reads work with AI off. Thin: validate, call the service."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_desk_overview_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.desk import DeskSummaryRead, DeskTurnPage
from app.services.desk_overview_service import DeskOverviewService

router = APIRouter(prefix="/desks", tags=["desks"])

READ = require(Permission.TRADE_READ)
Service = Annotated[DeskOverviewService, Depends(get_desk_overview_service)]


@router.get(
    "",
    response_model=list[DeskSummaryRead],
    summary="List the desks",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def list_desks(
    service: Service, current: CurrentUser = Depends(READ)
) -> list[DeskSummaryRead]:
    """Always four rows, in desk order, with the cases the caller may read."""
    return await service.list(current)


@router.get(
    "/{desk}/turns",
    response_model=DeskTurnPage,
    summary="List a desk's turns",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def list_desk_turns(
    desk: str,
    service: Service,
    current: CurrentUser = Depends(READ),
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> DeskTurnPage:
    """Newest first, across the desk's cases on records the caller may read."""
    return await service.turns(desk, current, cursor=cursor, limit=limit)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1590
