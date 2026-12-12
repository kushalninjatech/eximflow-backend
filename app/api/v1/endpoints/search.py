"""Open a record by its number (SH-03) and search across records (SH-04)."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_search_service
from app.api.screens import screens
from app.core.subjects import SubjectType
from app.schemas.search import LookupRead, SearchPage
from app.services.search_service import SearchService

router = APIRouter(tags=["search"])

Service = Annotated[SearchService, Depends(get_search_service)]


@router.get(
    "/lookup",
    response_model=LookupRead,
    summary="Open a record by its number (EXP-0418, QT-26-114, PI, invoice, BL, container...)",
    openapi_extra=screens("SH-03"),
)
async def lookup_record(
    ref: Annotated[str, Query(min_length=2, max_length=100)], service: Service
) -> LookupRead:
    return await service.lookup(ref)


@router.get(
    "/search",
    response_model=SearchPage,
    summary="Search names, references and numbers",
    openapi_extra=screens("SH-03", "SH-04"),
)
async def search_records(
    q: Annotated[str, Query(min_length=2, max_length=100)],
    service: Service,
    types: Annotated[list[SubjectType] | None, Query()] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=50)] = None,
) -> SearchPage:
    return await service.search(q, types, cursor=cursor, limit=limit)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 760
