"""LC terms sheets (LC-07; ADR 0137): before the buyer opens a letter of credit, the terms we can
comply with, from the sales order, the rule packs and UCP 600 defaults, generated as a document
through compose; and how a received LC compares with them (LC-03c) — thin.

Reading needs `trade:read`, writing `trade:write`. Edits and `mark-sent` take `If-Match`
(required for edits). Sending the sheet to the buyer is a message from the record (the composer);
`mark-sent` records that it went.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, get_lc_terms_sheet_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.lc_terms_sheet import (
    LcTermsSheetCreate,
    LcTermsSheetRead,
    LcTermsSheetSent,
    LcTermsSheetUpdate,
    TermsSheetComparison,
)
from app.services.idempotency_service import IdempotencyService
from app.services.lc_terms_sheet_service import LcTermsSheetService

router = APIRouter(
    prefix="/orders/sales-orders/{sales_order_id}/lc-terms-sheets", tags=["LC terms sheets"]
)
lc_router = APIRouter(prefix="/letters-of-credit", tags=["LC terms sheets"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
Service = Annotated[LcTermsSheetService, Depends(get_lc_terms_sheet_service)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
ITEM = "/{lc_terms_sheet_id}"


@router.get(
    "",
    response_model=list[LcTermsSheetRead],
    dependencies=READ,
    summary="The order's LC terms sheets, newest revision first",
    openapi_extra=screens("LC-07"),
)
async def list_lc_terms_sheets(
    sales_order_id: uuid.UUID, service: Service
) -> list[LcTermsSheetRead]:
    return await service.revisions(sales_order_id)


@router.post(
    "",
    response_model=LcTermsSheetRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Prepare the LC terms we can comply with, and generate the terms sheet",
    openapi_extra=screens("LC-07"),
)
async def create_lc_terms_sheet(
    sales_order_id: uuid.UUID,
    body: LcTermsSheetCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> LcTermsSheetRead:
    """A new revision replaces the order's current sheet and keeps its number."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(sales_order_id, body),
        model=LcTermsSheetRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=LcTermsSheetRead,
    dependencies=READ,
    summary="An LC terms sheet with each clause's source",
    openapi_extra=screens("LC-07"),
)
async def get_lc_terms_sheet(
    sales_order_id: uuid.UUID, lc_terms_sheet_id: uuid.UUID, response: Response, service: Service
) -> LcTermsSheetRead:
    result = await service.get(sales_order_id, lc_terms_sheet_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=LcTermsSheetRead,
    dependencies=WRITE,
    summary="Edit a draft terms sheet; the document is generated again",
    openapi_extra=screens("LC-07"),
)
async def update_lc_terms_sheet(
    sales_order_id: uuid.UUID,
    lc_terms_sheet_id: uuid.UUID,
    body: LcTermsSheetUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LcTermsSheetRead:
    result = await service.update(
        sales_order_id, lc_terms_sheet_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/mark-sent",
    response_model=LcTermsSheetRead,
    dependencies=WRITE,
    summary="Record that the terms sheet was sent to the buyer",
    openapi_extra=screens("LC-07"),
)
async def mark_lc_terms_sheet_sent(
    sales_order_id: uuid.UUID,
    lc_terms_sheet_id: uuid.UUID,
    body: LcTermsSheetSent,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> LcTermsSheetRead:
    result = await service.mark_sent(
        sales_order_id,
        lc_terms_sheet_id,
        body,
        expected_version=parse_if_match(if_match) if if_match is not None else None,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@lc_router.get(
    "/{letter_of_credit_id}/terms-sheet-comparison",
    response_model=TermsSheetComparison,
    dependencies=READ,
    summary="How a received LC compares with the terms sheet sent to the buyer",
    openapi_extra=screens("LC-03c"),
)
async def get_lc_terms_sheet_comparison(
    letter_of_credit_id: uuid.UUID, service: Service
) -> TermsSheetComparison:
    """Every term the LC grants less favourably than the sheet asked for, keyed by the scrutiny
    clause it belongs to; the same deviations are flagged in `GET …/scrutiny`."""
    return await service.comparison(letter_of_credit_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1000
EXTRA_ROUTERS: Final[tuple[tuple[int, APIRouter], ...]] = ((1010, lc_router),)
