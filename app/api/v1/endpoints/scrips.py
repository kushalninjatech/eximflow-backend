"""Duty-credit scrips (ADR 0377, INC-03) — thin.

Record only: nothing is read from or written to the authority's ledger. Reads need
`finance:read`, writes `finance:write`.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_scrip_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.scrip import (
    ScripCreate,
    ScripRead,
    ScripStatus,
    ScripTransfer,
    ScripUpdate,
    ScripUtilise,
)
from app.services.idempotency_service import IdempotencyService
from app.services.scrip_service import ScripService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("INC-03")
ITEM = "/{scrip_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[ScripService, Depends(get_scrip_service)]

router = APIRouter(prefix="/scrips", tags=["scrips"])


@router.get(
    "",
    response_model=Page[ScripRead],
    dependencies=READ,
    summary="Duty-credit scrips, soonest expiry first",
    openapi_extra=SCREENS,
)
async def list_scrips(
    service: Service,
    status_: Annotated[list[ScripStatus] | None, Query(alias="status")] = None,
    programme_code: Annotated[
        str | None, Query(min_length=1, max_length=48, description="A pack programme (RODTEP)")
    ] = None,
    expiring_before: Annotated[
        date | None, Query(description="Only scrips expiring before this date")
    ] = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[ScripRead]:
    return await service.list(
        statuses=status_,
        programme_code=programme_code,
        expiring_before=expiring_before,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=ScripRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Record a duty-credit scrip the authority issued",
    openapi_extra=SCREENS,
)
async def create_scrip(
    body: ScripCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> ScripRead:
    """The expiry date defaults to the issue date plus the pack's validity for the programme."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ScripRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=ScripRead,
    dependencies=READ,
    summary="A scrip with its movements and the claims it came from",
    openapi_extra=SCREENS,
)
async def get_scrip(scrip_id: uuid.UUID, response: Response, service: Service) -> ScripRead:
    result = await service.get(scrip_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=ScripRead,
    dependencies=WRITE,
    summary="Edit a scrip's notes, or its expiry date with a reason",
    openapi_extra=SCREENS,
)
async def update_scrip(
    scrip_id: uuid.UUID,
    body: ScripUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ScripRead:
    result = await service.update(scrip_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/utilise",
    response_model=ScripRead,
    dependencies=WRITE,
    summary="Record credit used from a scrip against an import's duty",
    openapi_extra=SCREENS,
)
async def utilise_scrip(
    scrip_id: uuid.UUID,
    body: ScripUtilise,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ScripRead:
    result = await service.utilise(scrip_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/transfer",
    response_model=ScripRead,
    dependencies=WRITE,
    summary="Record a scrip transferred (sold) to another trader",
    openapi_extra=SCREENS,
)
async def transfer_scrip(
    scrip_id: uuid.UUID,
    body: ScripTransfer,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ScripRead:
    """The price may be below the amount (scrips sell at a discount): the difference is reported
    as `transfer_discount`, never booked as a cost here."""
    result = await service.transfer(scrip_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    f"{ITEM}/movements/{{movement_id}}",
    response_model=ScripRead,
    dependencies=WRITE,
    summary="Reverse a use or transfer entered by mistake, with a reason",
    openapi_extra=SCREENS,
)
async def reverse_scrip_movement(
    scrip_id: uuid.UUID,
    movement_id: uuid.UUID,
    response: Response,
    service: Service,
    reason: Annotated[
        str, Query(min_length=1, max_length=500, description="Why the entry is reversed")
    ],
    if_match: IfMatch = None,
) -> ScripRead:
    """The entry stays in the scrip's history with the reason; the balance and status come back
    exactly."""
    result = await service.reverse(
        scrip_id, movement_id, reason=reason.strip(), expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1140
