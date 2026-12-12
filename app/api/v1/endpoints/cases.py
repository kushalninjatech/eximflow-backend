"""Cases (BM-168) — thin: complaints and requests from buyers and suppliers tracked to resolution.

A case is a record: nothing is sent from here (replies go through the message composer on the
linked conversation). Reads need `trade:read`, writes `trade:write`; the response targets are a
workspace setting (`settings:manage`).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_case_service,
    get_case_settings_service,
    get_idempotency_service,
    require,
)
from app.api.screens import screens
from app.core.constants import CaseCategory, CasePriority, CaseStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.case import (
    CaseCreate,
    CaseLinkCreate,
    CaseRead,
    CaseSettingsRead,
    CaseSettingsUpdate,
    CaseTransition,
    CaseUpdate,
)
from app.schemas.pagination import Page
from app.services.case_service import CaseService, CaseSettingsService
from app.services.idempotency_service import IdempotencyService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
SCREENS = screens("CAS-01", "CAS-02")
ITEM = "/{case_id}"

IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[CaseService, Depends(get_case_service)]

router = APIRouter(prefix="/cases", tags=["cases"])
settings_router = APIRouter(prefix="/settings", tags=["cases"])


@router.get(
    "",
    response_model=Page[CaseRead],
    dependencies=READ,
    summary="Cases, newest first",
    openapi_extra=SCREENS,
)
async def list_cases(
    service: Service,
    q: Annotated[str | None, Query(max_length=200, description="Search number and subject")] = None,
    status_: Annotated[list[CaseStatus] | None, Query(alias="status")] = None,
    party_id: uuid.UUID | None = None,
    owner_id: uuid.UUID | None = None,
    priority: CasePriority | None = None,
    category: CaseCategory | None = None,
    overdue: Annotated[
        bool | None, Query(description="Past the response target and still unresolved")
    ] = None,
    include_archived: Annotated[bool, Query(description="Also list archived cases.")] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[CaseRead]:
    return await service.list(
        statuses=status_,
        party_id=party_id,
        owner_id=owner_id,
        priority=priority,
        category=category,
        overdue=overdue,
        q=q.strip() if q and q.strip() else None,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=CaseRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Open a case for a customer or supplier",
    openapi_extra=SCREENS,
)
async def create_case(
    body: CaseCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> CaseRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=CaseRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=CaseRead,
    dependencies=READ,
    summary="One case with its links",
    openapi_extra=SCREENS,
)
async def get_case(case_id: uuid.UUID, response: Response, service: Service) -> CaseRead:
    result = await service.get(case_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=CaseRead,
    dependencies=WRITE,
    summary="Change a case's category, priority, subject, description or owner",
    openapi_extra=SCREENS,
)
async def update_case(
    case_id: uuid.UUID,
    body: CaseUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> CaseRead:
    result = await service.update(case_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/links",
    response_model=CaseRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Link an order, shipment, invoice or return to a case",
    openapi_extra=SCREENS,
)
async def add_case_link(
    case_id: uuid.UUID, body: CaseLinkCreate, response: Response, service: Service
) -> CaseRead:
    result = await service.add_link(case_id, body)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    f"{ITEM}/links/{{link_id}}",
    response_model=CaseRead,
    dependencies=WRITE,
    summary="Remove a link from a case",
    openapi_extra=SCREENS,
)
async def remove_case_link(
    case_id: uuid.UUID, link_id: uuid.UUID, response: Response, service: Service
) -> CaseRead:
    result = await service.remove_link(case_id, link_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/transitions",
    response_model=CaseRead,
    dependencies=WRITE,
    summary="Move a case along its workflow (resolving needs a resolution note)",
    openapi_extra=SCREENS,
)
async def transition_case(
    case_id: uuid.UUID,
    body: CaseTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> CaseRead:
    result = await service.transition(case_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@settings_router.get(
    "/cases",
    response_model=CaseSettingsRead,
    dependencies=READ,
    summary="Get the response targets per priority",
    openapi_extra=SCREENS,
)
async def get_case_settings(
    response: Response, service: CaseSettingsService = Depends(get_case_settings_service)
) -> CaseSettingsRead:
    result = await service.get()
    response.headers["ETag"] = etag_for(result.version)
    return result


@settings_router.put(
    "/cases",
    response_model=CaseSettingsRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    summary="Set the response targets per priority (hours; a priority left out goes back to its default)",
    openapi_extra=SCREENS,
)
async def update_case_settings(
    body: CaseSettingsUpdate,
    response: Response,
    if_match: IfMatch = None,
    service: CaseSettingsService = Depends(get_case_settings_service),
) -> CaseSettingsRead:
    result = await service.update(
        body, expected_version=parse_if_match(if_match) if if_match is not None else None
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1360
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ((1370, settings_router),)
