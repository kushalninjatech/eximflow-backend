"""Origin worksheets and trade agreements (ORG-01, ADR 0287) — thin.

Reads need `trade:read`, writes `trade:write`. Worksheets are versioned: PATCH and confirm require
`If-Match`; the create accepts an `Idempotency-Key`. Every create and edit recomputes the result.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_origin_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.origin import (
    OriginAgreementRead,
    OriginWorksheetCreate,
    OriginWorksheetRead,
    OriginWorksheetUpdate,
)
from app.schemas.pagination import Page
from app.services.idempotency_service import IdempotencyService
from app.services.origin_service import OriginWorksheetService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
SCREENS = screens("ORG-01")
ITEM = "/origin-worksheets/{worksheet_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[OriginWorksheetService, Depends(get_origin_service)]

router = APIRouter(tags=["origin"])


@router.get(
    "/origin/agreements",
    response_model=list[OriginAgreementRead],
    dependencies=READ,
    summary="Trade agreements an origin worksheet can be checked against",
    openapi_extra=SCREENS,
)
async def list_origin_agreements(service: Service) -> list[OriginAgreementRead]:
    """`status` is `to_verify` until a qualified person checked the agreement's rules against
    their source."""
    return service.list_agreements()


@router.post(
    "/products/{product_id}/origin-worksheets",
    response_model=OriginWorksheetRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Fill an origin worksheet for a product and get pass or fail",
    openapi_extra=SCREENS,
)
async def create_origin_worksheet(
    product_id: uuid.UUID,
    body: OriginWorksheetCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> OriginWorksheetRead:
    """The HS code defaults to the product's. Inputs must be in the price currency (422
    `origin_input_currency_mismatch`); an unknown agreement is 422 `origin_agreement_unknown`."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(product_id, body),
        model=OriginWorksheetRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    "/products/{product_id}/origin-worksheets",
    response_model=Page[OriginWorksheetRead],
    dependencies=READ,
    summary="A product's origin worksheets, newest first",
    openapi_extra=SCREENS,
)
async def list_origin_worksheets(
    product_id: uuid.UUID,
    service: Service,
    agreement_code: Annotated[
        str | None, Query(max_length=32, description="Only this agreement's worksheets")
    ] = None,
    include_archived: Annotated[
        bool,
        Query(description="Include archived (replaced) revisions (workspace admins only)"),
    ] = False,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[OriginWorksheetRead]:
    return await service.list_for_product(
        product_id,
        agreement_code=agreement_code,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    ITEM,
    response_model=OriginWorksheetRead,
    dependencies=READ,
    summary="An origin worksheet with its result",
    openapi_extra=SCREENS,
)
async def get_origin_worksheet(
    worksheet_id: uuid.UUID, response: Response, service: Service
) -> OriginWorksheetRead:
    result = await service.get(worksheet_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=OriginWorksheetRead,
    dependencies=WRITE,
    summary="Change an origin worksheet and recompute its result",
    openapi_extra=SCREENS,
)
async def update_origin_worksheet(
    worksheet_id: uuid.UUID,
    body: OriginWorksheetUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> OriginWorksheetRead:
    """Only the fields sent change; `inputs` replaces the whole list. A confirmed worksheet is
    locked: the edit archives it and answers with the new revision (`supersedes_id`)."""
    result = await service.update(worksheet_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/confirm",
    response_model=OriginWorksheetRead,
    dependencies=WRITE,
    summary="Confirm a passing origin worksheet, which locks it",
    openapi_extra=SCREENS,
)
async def confirm_origin_worksheet(
    worksheet_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> OriginWorksheetRead:
    """409 `origin_worksheet_not_passing` unless the worksheet passes (checked again against the
    agreement as it is now); 409 `origin_worksheet_confirmed` when already confirmed."""
    result = await service.confirm(worksheet_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1350
