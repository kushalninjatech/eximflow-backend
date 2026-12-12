"""Courier dispatches — thin endpoints (ADR 0357, DOC-11). `trade:read` to read,
`documents:write` to write. Responses carry the dispatch's `ETag`; PATCH and DELETE need
`If-Match`; create takes an `Idempotency-Key`. No courier is called: the tracking link is built
from a static template."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_courier_dispatch_service, get_idempotency_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.courier_dispatch import (
    CourierDispatchCreate,
    CourierDispatchPage,
    CourierDispatchRead,
    CourierDispatchUpdate,
)
from app.services.courier_dispatch_service import CourierDispatchService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/courier-dispatches", tags=["documents"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.DOCUMENTS_WRITE))]

Service = Annotated[CourierDispatchService, Depends(get_courier_dispatch_service)]
Idempotency = Annotated[IdempotencyService, Depends(get_idempotency_service)]
IfMatch = Annotated[str | None, Header()]
IdempotencyKey = Annotated[str | None, Header()]


@router.get(
    "",
    response_model=CourierDispatchPage,
    dependencies=READ,
    operation_id="list_courier_dispatches",
    summary="List courier dispatches",
    description="Live dispatches, newest first; `shipment_id` narrows to one shipment.",
    openapi_extra=screens("DOC-11"),
)
async def list_courier_dispatches(
    service: Service,
    shipment_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> CourierDispatchPage:
    return await service.list(shipment_id=shipment_id, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=CourierDispatchRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    operation_id="create_courier_dispatch",
    summary="Record a courier dispatch",
    description=(
        "Original documents sent by courier: courier, AWB, recipient and what was inside."
        " Starts `prepared`. 422 `dispatch_document_foreign` / `dispatch_set_foreign` for a"
        " document or set of another shipment, 422 `courier_name_required` for courier `other`"
        " without a name."
    ),
    openapi_extra=screens("DOC-11"),
)
async def create_courier_dispatch(
    body: CourierDispatchCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Idempotency,
    idempotency_key: IdempotencyKey = None,
) -> CourierDispatchRead:
    created = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=CourierDispatchRead,
    )
    response.headers["ETag"] = etag_for(created.version)
    return created


@router.get(
    "/{dispatch_id}",
    response_model=CourierDispatchRead,
    dependencies=READ,
    operation_id="get_courier_dispatch",
    summary="Get a courier dispatch",
    openapi_extra=screens("DOC-11"),
)
async def get_courier_dispatch(
    dispatch_id: uuid.UUID, response: Response, service: Service
) -> CourierDispatchRead:
    found = await service.get(dispatch_id)
    response.headers["ETag"] = etag_for(found.version)
    return found


@router.patch(
    "/{dispatch_id}",
    response_model=CourierDispatchRead,
    dependencies=WRITE,
    operation_id="update_courier_dispatch",
    summary="Change a courier dispatch",
    description=(
        "Fields left out stay as they are; `contents`, when sent, replaces the whole list."
        " `status` moves prepared -> sent -> delivered | returned and stamps `sent_at` /"
        " `delivered_at` (now unless given). 409 `dispatch_transition_invalid` for a move that"
        " goes back; 422 `dispatch_dates_invalid` for dates the status doesn't have."
    ),
    openapi_extra=screens("DOC-11"),
)
async def update_courier_dispatch(
    dispatch_id: uuid.UUID,
    body: CourierDispatchUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> CourierDispatchRead:
    updated = await service.update(dispatch_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(updated.version)
    return updated


@router.delete(
    "/{dispatch_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    operation_id="archive_courier_dispatch",
    summary="Archive a courier dispatch",
    openapi_extra=screens("DOC-11"),
)
async def archive_courier_dispatch(
    dispatch_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(dispatch_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1680
