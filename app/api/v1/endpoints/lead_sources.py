"""Lead sources (LEAD-01, ticket #316): each website form or marketplace that posts leads to its
own intake URL. `settings:manage` for every route; the signing secret is returned only by create
and rotate. Every response carries `intake_path`, whose token is the only credential of a `token`
mode source, so none of them may be cached (`Cache-Control: no-store`)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_lead_source_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.lead_source import (
    LeadSecret,
    LeadSourceCreate,
    LeadSourceRead,
    LeadSourceSecret,
    LeadSourceUpdate,
)
from app.schemas.pagination import Page
from app.services.lead_source_service import LeadSourceService

router = APIRouter(
    prefix="/lead-sources",
    tags=["lead-sources"],
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
)
LEADS = screens("LEAD-01")
Service = Annotated[LeadSourceService, Depends(get_lead_source_service)]
NO_STORE = "no-store"


@router.get(
    "", response_model=Page[LeadSourceRead], summary="List lead sources", openapi_extra=LEADS
)
async def list_lead_sources(
    service: Service,
    response: Response,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[LeadSourceRead]:
    response.headers["Cache-Control"] = NO_STORE
    return await service.list(include_archived=include_archived, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=LeadSourceSecret,
    status_code=status.HTTP_201_CREATED,
    summary="Add a lead source",
    openapi_extra=LEADS,
)
async def create_lead_source(
    body: LeadSourceCreate, response: Response, service: Service
) -> LeadSourceSecret:
    """`secret` is shown once: it signs deliveries in `hmac` mode. `intake_path` (under
    `/api/v1`) is where the website form or marketplace posts its leads."""
    source = await service.create(body)
    response.headers["ETag"] = etag_for(source.version)
    response.headers["Cache-Control"] = NO_STORE
    return source


@router.get(
    "/{source_id}",
    response_model=LeadSourceRead,
    summary="Get a lead source",
    openapi_extra=LEADS,
)
async def get_lead_source(
    source_id: uuid.UUID, response: Response, service: Service
) -> LeadSourceRead:
    source = await service.get(source_id)
    response.headers["ETag"] = etag_for(source.version)
    response.headers["Cache-Control"] = NO_STORE
    return source


@router.patch(
    "/{source_id}",
    response_model=LeadSourceRead,
    summary="Change a lead source",
    openapi_extra=LEADS,
)
async def update_lead_source(
    source_id: uuid.UUID,
    body: LeadSourceUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> LeadSourceRead:
    source = await service.update(source_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(source.version)
    response.headers["Cache-Control"] = NO_STORE
    return source


@router.delete(
    "/{source_id}",
    response_model=LeadSourceRead,
    summary="Archive a lead source",
    openapi_extra=LEADS,
)
async def archive_lead_source(
    source_id: uuid.UUID, response: Response, service: Service
) -> LeadSourceRead:
    """Its intake URL stops answering (404); the enquiries its leads made stay."""
    response.headers["Cache-Control"] = NO_STORE
    return await service.archive(source_id)


@router.post(
    "/{source_id}/rotate-secret",
    response_model=LeadSecret,
    summary="Rotate a lead source's signing secret",
    openapi_extra=LEADS,
)
async def rotate_lead_source_secret(
    source_id: uuid.UUID, response: Response, service: Service
) -> LeadSecret:
    """The new secret, shown once; the old one stops working at once."""
    response.headers["Cache-Control"] = NO_STORE
    return await service.rotate_secret(source_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1390
