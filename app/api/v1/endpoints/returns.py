"""Returns and re-imports (RET-01, RET-02; ADR 0413) — thin.

Reads need `trade:read`, writes `trade:write`. Agreeing is open to `trade:write` or
`finance:write` at the route; the service then asks `finance:write` for a credit-note return (it
books a credit note) and `trade:write` for any other.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_return_service, require, require_any
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.order_constants import ReturnStatus
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.trade_return import (
    ReimportShipmentRead,
    ReturnCreate,
    ReturnRead,
    ReturnTransition,
    ReturnUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.return_service import ReturnService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
AGREE = [Depends(require_any(Permission.TRADE_WRITE, Permission.FINANCE_WRITE))]
LIST_SCREENS = screens("RET-01")
SCREENS = screens("RET-02")
ITEM = "/{return_id}"

IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[ReturnService, Depends(get_return_service)]

router = APIRouter(prefix="/returns", tags=["returns"])


@router.get(
    "",
    response_model=Page[ReturnRead],
    dependencies=READ,
    summary="Returns of rejected goods, newest first",
    openapi_extra=LIST_SCREENS,
)
async def list_returns(
    service: Service,
    status_: Annotated[ReturnStatus | None, Query(alias="status")] = None,
    buyer_id: uuid.UUID | None = None,
    shipment_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[ReturnRead]:
    return await service.list(
        status=status_, buyer_id=buyer_id, shipment_id=shipment_id, cursor=cursor, limit=limit
    )


@router.post(
    "",
    response_model=ReturnRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Open a return against a shipment's lines (and its invoice)",
    openapi_extra=SCREENS,
)
async def create_return(
    body: ReturnCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> ReturnRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ReturnRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=ReturnRead,
    dependencies=READ,
    summary="A return with its lines, credit note and re-import shipment",
    openapi_extra=SCREENS,
)
async def get_return(return_id: uuid.UUID, response: Response, service: Service) -> ReturnRead:
    result = await service.get(return_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=ReturnRead,
    dependencies=WRITE,
    summary="Change an open return: invoice, lines, resolution, physical return",
    openapi_extra=SCREENS,
)
async def update_return(
    return_id: uuid.UUID,
    body: ReturnUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ReturnRead:
    result = await service.update(return_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/agree",
    response_model=ReturnRead,
    dependencies=AGREE,
    summary="Agree the resolution (a credit-note return books its credit note)",
    openapi_extra=SCREENS,
)
async def agree_return(
    return_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> ReturnRead:
    result = await service.agree(return_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/reimport-shipment",
    response_model=ReimportShipmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Create the import shipment that brings the returned goods back",
    openapi_extra=SCREENS,
)
async def create_reimport_shipment(
    return_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> ReimportShipmentRead:
    result, version = await service.create_reimport_shipment(
        return_id, expected_version=parse_if_match(if_match)
    )
    # The return's new version, so the next If-Match (in transit) needs no re-read.
    response.headers["ETag"] = etag_for(version)
    return result


@router.post(
    f"{ITEM}/transitions",
    response_model=ReturnRead,
    dependencies=WRITE,
    summary="Move a return: in transit, received, closed or cancelled (with a reason)",
    openapi_extra=SCREENS,
)
async def transition_return(
    return_id: uuid.UUID,
    body: ReturnTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ReturnRead:
    result = await service.transition(return_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1410
