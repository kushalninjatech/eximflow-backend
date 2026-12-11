"""Place picker: UN/LOCODE locations and the workspace's own places in one list (SHP-02, SET-10).
Per tenant, so never cached publicly (unlike `/reference`)."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.deps import require
from app.api.deps.places import get_place_search_service
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.places import PlaceRead
from app.services.place_search_service import PlaceSearchService

router = APIRouter(prefix="/places", tags=["reference"])
ROUTER_ORDER: Final[int] = 1000


@router.get(
    "",
    response_model=list[PlaceRead],
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="Find a place: UN/LOCODE locations and your own places",
    openapi_extra=screens("SHP-02", "SET-10"),
    operation_id="search_places",
)
async def search_places(
    q: Annotated[
        str | None,
        Query(max_length=100, description="Name contains, or code starts with."),
    ] = None,
    country: Annotated[
        str | None, Query(pattern=r"^[A-Za-z]{2}$", description="ISO 3166-1 alpha-2.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    service: PlaceSearchService = Depends(get_place_search_service),
) -> list[PlaceRead]:
    return await service.search(q=q, country=country, limit=limit)
