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
    ScripSalePaymentStatus,
    ScripSaleRead,
    ScripSaleReceiptCreate,
    ScripStatus,
    ScripSummary,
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


# --- #868 scrip sale: declared before `GET /{scrip_id}`, or "sales" is read as a scrip id.
@router.get(
    "/sales",
    response_model=Page[ScripSaleRead],
    dependencies=READ,
    summary="Scrip sales with what each buyer has paid, due soonest first",
    openapi_extra=SCREENS,
)
async def list_scrip_sales(
    service: Service,
    payment_status: Annotated[list[ScripSalePaymentStatus] | None, Query()] = None,
    buyer_party_id: uuid.UUID | None = None,
    due_before: Annotated[date | None, Query(description="Only sales due before this date")] = None,
    cursor: str | None = None,
    limit: Limit = None,
) -> Page[ScripSaleRead]:
    """Without `payment_status`, every tracked sale; sales recorded before payments were tracked
    only when `not_tracked` is asked for."""
    return await service.sales(
        statuses=payment_status,
        buyer_party_id=buyer_party_id,
        due_before=due_before,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/summary",
    response_model=ScripSummary,
    dependencies=READ,
    summary="Scrips issued, used, sold and lapsed, with sale prices and the average discount",
    openapi_extra=SCREENS,
)
async def scrip_summary(
    service: Service,
    issued_from: Annotated[date | None, Query(description="Scrips issued on or after")] = None,
    issued_to: Annotated[date | None, Query(description="Scrips issued on or before")] = None,
    programme_code: Annotated[str | None, Query(min_length=1, max_length=48)] = None,
) -> ScripSummary:
    """One line per programme and currency; currencies are never added together."""
    return await service.summary(
        issued_from=issued_from, issued_to=issued_to, programme_code=programme_code
    )


# --- end #868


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


# --- #868 scrip sale
@router.post(
    f"{ITEM}/movements/{{movement_id}}/receipts",
    response_model=ScripRead,
    dependencies=WRITE,
    summary="Record money received for a scrip sale, optionally matched to a bank receipt",
    openapi_extra=SCREENS,
)
async def record_scrip_sale_receipt(
    scrip_id: uuid.UUID,
    movement_id: uuid.UUID,
    body: ScripSaleReceiptCreate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ScripRead:
    """A matched bank receipt keeps that much of its amount for this sale, so it can't also be
    applied to an invoice."""
    result = await service.record_receipt(
        scrip_id, movement_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.delete(
    f"{ITEM}/movements/{{movement_id}}/receipts/{{receipt_id}}",
    response_model=ScripRead,
    dependencies=WRITE,
    summary="Reverse money recorded for a scrip sale by mistake, with a reason",
    openapi_extra=SCREENS,
)
async def reverse_scrip_sale_receipt(
    scrip_id: uuid.UUID,
    movement_id: uuid.UUID,
    receipt_id: uuid.UUID,
    response: Response,
    service: Service,
    reason: Annotated[
        str, Query(min_length=1, max_length=500, description="Why the entry is reversed")
    ],
    if_match: IfMatch = None,
) -> ScripRead:
    """The receipt stays listed with the reason; the sale's totals and a matched bank receipt's
    allocated amount come back exactly."""
    result = await service.reverse_receipt(
        scrip_id,
        movement_id,
        receipt_id,
        reason=reason.strip(),
        expected_version=parse_if_match(if_match),
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# --- end #868

# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1140
