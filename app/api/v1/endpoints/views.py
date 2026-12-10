"""View preferences (per user and page, team default) and saved views."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import get_view_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.shipment_constants import ViewPage
from app.schemas.view import (
    SavedViewCreate,
    SavedViewRead,
    SavedViewUpdate,
    ViewPreferenceRead,
    ViewPreferenceWrite,
)
from app.services.view_service import ViewService

router = APIRouter(tags=["views"])

MEMBER = [Depends(require(Permission.TENANT_READ))]
ADMIN = [Depends(require(Permission.SETTINGS_MANAGE))]
Service = Annotated[ViewService, Depends(get_view_service)]


# ---------------------------------------------------------------- preferences


@router.get(
    "/me/view-preferences/{page}",
    response_model=ViewPreferenceRead,
    dependencies=MEMBER,
    openapi_extra=screens("DOC-01", "PTY-01", "SHP-01"),
)
async def get_view_preference(page: ViewPage, service: Service) -> ViewPreferenceRead:
    return await service.get_preference(page)


@router.put(
    "/me/view-preferences/{page}",
    response_model=ViewPreferenceRead,
    dependencies=MEMBER,
    openapi_extra=screens("DOC-01", "PTY-01", "SHP-01"),
)
async def put_view_preference(
    page: ViewPage, body: ViewPreferenceWrite, service: Service
) -> ViewPreferenceRead:
    return await service.put_preference(page, body)


@router.delete(
    "/me/view-preferences/{page}",
    response_model=ViewPreferenceRead,
    dependencies=MEMBER,
    openapi_extra=screens("DOC-01", "PTY-01", "SHP-01"),
)
async def reset_view_preference(page: ViewPage, service: Service) -> ViewPreferenceRead:
    """Forget my settings for this page; returns what applies now (team or built-in default)."""
    return await service.reset_preference(page)


@router.get(
    "/view-preferences/{page}/team",
    response_model=ViewPreferenceRead,
    dependencies=MEMBER,
    openapi_extra=screens("DOC-01", "PTY-01", "SHP-01"),
)
async def get_team_view_preference(page: ViewPage, service: Service) -> ViewPreferenceRead:
    return await service.get_team_default(page)


@router.put(
    "/view-preferences/{page}/team",
    response_model=ViewPreferenceRead,
    dependencies=ADMIN,
    openapi_extra=screens("DOC-01", "PTY-01", "SHP-01"),
)
async def put_team_view_preference(
    page: ViewPage, body: ViewPreferenceWrite, service: Service
) -> ViewPreferenceRead:
    return await service.put_team_default(page, body)


# ---------------------------------------------------------------- saved views


@router.get(
    "/saved-views",
    response_model=list[SavedViewRead],
    dependencies=MEMBER,
    openapi_extra=screens("RPT-02"),
)
async def list_saved_views(service: Service, page: ViewPage | None = None) -> list[SavedViewRead]:
    return await service.list_saved(page)


@router.post(
    "/saved-views",
    response_model=SavedViewRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=MEMBER,
    openapi_extra=screens("RPT-02"),
)
async def create_saved_view(
    body: SavedViewCreate, response: Response, service: Service
) -> SavedViewRead:
    view = await service.create_saved(body)
    response.headers["ETag"] = etag_for(view.version)
    return view


@router.get(
    "/saved-views/{saved_view_id}",
    response_model=SavedViewRead,
    dependencies=MEMBER,
    openapi_extra=screens("RPT-02"),
)
async def get_saved_view(
    saved_view_id: uuid.UUID, response: Response, service: Service
) -> SavedViewRead:
    view = await service.get_saved(saved_view_id)
    response.headers["ETag"] = etag_for(view.version)
    return view


@router.patch(
    "/saved-views/{saved_view_id}",
    response_model=SavedViewRead,
    dependencies=MEMBER,
    openapi_extra=screens("RPT-02"),
)
async def update_saved_view(
    saved_view_id: uuid.UUID,
    body: SavedViewUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> SavedViewRead:
    view = await service.update_saved(
        saved_view_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(view.version)
    return view


@router.delete(
    "/saved-views/{saved_view_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=MEMBER,
    openapi_extra=screens("RPT-02"),
)
async def delete_saved_view(
    saved_view_id: uuid.UUID,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.delete_saved(saved_view_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 360
