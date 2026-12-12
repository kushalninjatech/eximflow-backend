"""Extension, write-off and reduction requests for unrealised export proceeds (ADR 0375,
RLS-05) — thin.

Record only: nothing is sent to the bank from here. Reads need `finance:read`, writes
`finance:write`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_realisation_request_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.packs.base import RealisationRequestKind
from app.schemas.pagination import Page
from app.schemas.realisation_request import (
    RealisationRequestCreate,
    RealisationRequestRead,
    RealisationRequestSend,
    RealisationRequestStatus,
    RealisationRequestUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.realisation_request_service import RealisationRequestService

READ = [Depends(require(Permission.FINANCE_READ))]
WRITE = [Depends(require(Permission.FINANCE_WRITE))]
SCREENS = screens("RLS-05")
ITEM = "/{realisation_request_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[RealisationRequestService, Depends(get_realisation_request_service)]

router = APIRouter(prefix="/realisation-requests", tags=["realisation-requests"])


@router.get(
    "",
    response_model=Page[RealisationRequestRead],
    dependencies=READ,
    summary="Extension, write-off and reduction requests, newest first",
    openapi_extra=SCREENS,
)
async def list_realisation_requests(
    service: Service,
    kind: RealisationRequestKind | None = None,
    status_: Annotated[list[RealisationRequestStatus] | None, Query(alias="status")] = None,
    realisation_id: Annotated[
        uuid.UUID | None, Query(description="Only requests naming this realisation record")
    ] = None,
    invoice_id: Annotated[
        uuid.UUID | None, Query(description="Only requests covering this invoice")
    ] = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[RealisationRequestRead]:
    return await service.list(
        kind=kind,
        statuses=status_,
        realisation_id=realisation_id,
        invoice_id=invoice_id,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=RealisationRequestRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Raise an extension, write-off or reduction request for open export invoices",
    openapi_extra=SCREENS,
)
async def create_realisation_request(
    body: RealisationRequestCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> RealisationRequestRead:
    """The pack must have a rule for the kind (409 `request_not_in_pack`); a request above one of
    its limits is recorded with an `above_pack_limit` warning. Nothing is sent."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=RealisationRequestRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=RealisationRequestRead,
    dependencies=READ,
    summary="A realisation request with its invoices, records and credit notes",
    # No x-screens: the API_PLAN row (orchestrator's file) doesn't list `GET …/{id}` yet.
)
async def get_realisation_request(
    realisation_request_id: uuid.UUID, response: Response, service: Service
) -> RealisationRequestRead:
    result = await service.get(realisation_request_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=RealisationRequestRead,
    dependencies=WRITE,
    summary="Edit a realisation request or record its status and the bank's decision",
    openapi_extra=SCREENS,
)
async def update_realisation_request(
    realisation_request_id: uuid.UUID,
    body: RealisationRequestUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> RealisationRequestRead:
    """`approved` (needs `bank_reference`) moves the linked records' deadlines for an extension,
    or books internal credit notes on the invoices for a write-off or reduction."""
    result = await service.update(
        realisation_request_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# --- #291 rrq letter (ADR 0375)
@router.post(
    ITEM + "/letter",
    response_model=RealisationRequestRead,
    dependencies=WRITE,
    summary="Draft the letter to the bank from the request (a new draft version if one exists)",
    openapi_extra=SCREENS,
)
async def draft_realisation_request_letter(
    realisation_request_id: uuid.UUID, response: Response, service: Service
) -> RealisationRequestRead:
    """Generated through the document engine as a `REALISATION_REQUEST` document (finalise it
    like any generated document); `letter_document_id` is set. 409 `request_not_draft`."""
    result = await service.draft_letter(realisation_request_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    ITEM + "/send",
    response_model=RealisationRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=WRITE,
    summary="Propose sending the finalised letter to the bank by email, for approval",
    openapi_extra=SCREENS,
)
async def send_realisation_request(
    realisation_request_id: uuid.UUID,
    body: RealisationRequestSend,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> RealisationRequestRead:
    """Creates one pending `send_document` approval (`approval_id`); nothing is sent until it
    is approved. The request becomes `sent` when the email is delivered. 409 `letter_missing`,
    `letter_not_final`, `request_not_draft`; 422 `bank_party_role`."""
    result = await service.send(
        realisation_request_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# --- end #291 rrq letter


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1150
