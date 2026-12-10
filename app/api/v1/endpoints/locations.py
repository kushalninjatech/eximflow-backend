"""Branches, plants, warehouses and offices (SET-05; ADR 0130 §6). Thin: the service decides.

Writes take `If-Match` (the location's ETag); creates accept an `Idempotency-Key`; `DELETE`
archives (409 lists the registrations and open orders still using the location).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_location_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.masters_constants import LocationKind
from app.core.permissions import Permission
from app.schemas.common import CountryCode
from app.schemas.entity import LocationCreate, LocationDetail, LocationRead, LocationUpdate
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.location_service import LocationService

router = APIRouter(prefix="/locations", tags=["locations"])

READ = [Depends(require(Permission.TENANT_READ))]
WRITE = [Depends(require(Permission.SETTINGS_MANAGE))]
SCREENS = screens("SET-05")


@router.get(
    "",
    response_model=Page[LocationRead],
    dependencies=READ,
    summary="List branches, plants and warehouses",
    openapi_extra=SCREENS,
)
async def list_locations(
    entity_id: uuid.UUID | None = None,
    kind: LocationKind | None = None,
    country: CountryCode | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived locations (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: LocationService = Depends(get_location_service),
) -> Page[LocationRead]:
    return await service.list(
        entity_id=entity_id,
        kind=kind.value if kind else None,
        country=country,
        q=q,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=LocationDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a branch, plant or warehouse",
    openapi_extra=SCREENS,
)
async def create_location(
    body: LocationCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: LocationService = Depends(get_location_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> LocationDetail:
    location = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=LocationDetail,
    )
    response.headers["ETag"] = etag_for(location.version)
    return location


@router.get(
    "/{location_id}",
    response_model=LocationDetail,
    dependencies=READ,
    summary="Get a location with its registrations",
    openapi_extra=SCREENS,
)
async def get_location(
    location_id: uuid.UUID,
    response: Response,
    service: LocationService = Depends(get_location_service),
) -> LocationDetail:
    location = await service.get(location_id)
    response.headers["ETag"] = etag_for(location.version)
    return location


@router.patch(
    "/{location_id}",
    response_model=LocationDetail,
    dependencies=WRITE,
    summary="Edit a location",
    openapi_extra=SCREENS,
)
async def update_location(
    location_id: uuid.UUID,
    body: LocationUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: LocationService = Depends(get_location_service),
) -> LocationDetail:
    location = await service.update(location_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(location.version)
    return location


@router.delete(
    "/{location_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a location (409 lists what still uses it)",
    openapi_extra=SCREENS,
)
async def delete_location(
    location_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: LocationService = Depends(get_location_service),
) -> None:
    await service.archive(location_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 110
