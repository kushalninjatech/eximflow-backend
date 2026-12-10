"""Supplier RFQs (RFQ-01) — thin.

Sending proposes one approval per supplier: nothing leaves until a person approves it. Reads need
`trade:read`, writes `trade:write`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_supplier_rfq_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.order_constants import SupplierRfqStatus
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.supplier_rfq import (
    SupplierRfqAward,
    SupplierRfqCreate,
    SupplierRfqFilter,
    SupplierRfqQuoteIn,
    SupplierRfqRead,
    SupplierRfqTransition,
    SupplierRfqUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.supplier_rfq_service import SupplierRfqService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
SCREENS = screens("RFQ-01")
ITEM = "/{rfq_id}"

IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
Service = Annotated[SupplierRfqService, Depends(get_supplier_rfq_service)]

router = APIRouter(prefix="/purchasing/rfqs", tags=["purchasing"])


@router.get(
    "",
    response_model=Page[SupplierRfqRead],
    dependencies=READ,
    summary="Requests for quotation sent to suppliers, newest first",
    openapi_extra=SCREENS,
)
async def list_supplier_rfqs(
    service: Service,
    status_: Annotated[SupplierRfqStatus | None, Query(alias="status")] = None,
    product_id: uuid.UUID | None = None,
    q: Annotated[
        str | None, Query(max_length=200, description="Search the reference, product name and SKU")
    ] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[SupplierRfqRead]:
    filters = SupplierRfqFilter(
        status=status_, product_id=product_id, q=q.strip() if q and q.strip() else None
    )
    return await service.list(filters=filters, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=SupplierRfqRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Ask several suppliers for a price on one product (optionally send it now)",
    openapi_extra=SCREENS,
)
async def create_supplier_rfq(
    body: SupplierRfqCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> SupplierRfqRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=SupplierRfqRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=SupplierRfqRead,
    dependencies=READ,
    summary="A request for quotation with the quotes received so far",
    openapi_extra=SCREENS,
)
async def get_supplier_rfq(
    rfq_id: uuid.UUID, response: Response, service: Service
) -> SupplierRfqRead:
    result = await service.get(rfq_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=SupplierRfqRead,
    dependencies=WRITE,
    summary="Change a draft request: product, quantity, date or suppliers",
    openapi_extra=SCREENS,
)
async def update_supplier_rfq(
    rfq_id: uuid.UUID,
    body: SupplierRfqUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SupplierRfqRead:
    result = await service.update(rfq_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/send",
    response_model=SupplierRfqRead,
    dependencies=WRITE,
    summary="Ask each supplier for a quote (one email per supplier, each waiting for approval)",
    openapi_extra=SCREENS,
)
async def send_supplier_rfq(
    rfq_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> SupplierRfqRead:
    result = await service.send(rfq_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/quotes",
    response_model=SupplierRfqRead,
    dependencies=WRITE,
    summary="Record a supplier's quote (a second quote from the same supplier replaces the first)",
    openapi_extra=SCREENS,
)
async def add_supplier_rfq_quote(
    rfq_id: uuid.UUID,
    body: SupplierRfqQuoteIn,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> SupplierRfqRead:
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_200_OK,
        call=lambda: service.add_quote(rfq_id, body),
        model=SupplierRfqRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/award",
    response_model=SupplierRfqRead,
    dependencies=WRITE,
    summary="Award one quote, optionally creating the draft purchase order",
    openapi_extra=SCREENS,
)
async def award_supplier_rfq(
    rfq_id: uuid.UUID,
    body: SupplierRfqAward,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SupplierRfqRead:
    result = await service.award(rfq_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/transitions",
    response_model=SupplierRfqRead,
    dependencies=WRITE,
    summary="Cancel a request (a reason is needed) or close an awarded one",
    openapi_extra=SCREENS,
)
async def transition_supplier_rfq(
    rfq_id: uuid.UUID,
    body: SupplierRfqTransition,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> SupplierRfqRead:
    result = await service.transition(rfq_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1290
