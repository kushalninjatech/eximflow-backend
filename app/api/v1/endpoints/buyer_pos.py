"""Buyer purchase orders on a sales order, compared with the quotation (SO-03, SO-02h; ADR 0136)
— thin.

A person types the PO's terms (`POST …/buyer-pos`) or has AI read the PO document
(`POST …/buyer-pos/extract`, Document reading; 409 `ai_feature_disabled` while it is off).
Differences from the accepted quotation are listed with their severity; each blocking or warning
one is decided (`POST …/decisions`) before the order can be confirmed. Reading needs
`trade:read`, writing `trade:write`. Writes to a capture take `If-Match`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_buyer_po_service, get_idempotency_service, require, require_ai
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.buyer_po import (
    BuyerPoCreate,
    BuyerPoDecisions,
    BuyerPoExtract,
    BuyerPoRead,
    BuyerPoUpdate,
)
from app.services.buyer_po_service import BuyerPoService
from app.services.idempotency_service import IdempotencyService

router = APIRouter(prefix="/orders/sales-orders/{sales_order_id}/buyer-pos", tags=["buyer POs"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
Service = Annotated[BuyerPoService, Depends(get_buyer_po_service)]
IfMatch = Annotated[str | None, Header()]
IdemKey = Annotated[str | None, Header()]
ITEM = "/{buyer_po_id}"


@router.get(
    "",
    response_model=list[BuyerPoRead],
    dependencies=READ,
    summary="Every capture of the buyer's PO on the order, newest first, with its differences",
    openapi_extra=screens("SO-02h"),
)
async def list_buyer_pos(sales_order_id: uuid.UUID, service: Service) -> list[BuyerPoRead]:
    return await service.revisions(sales_order_id)


@router.post(
    "",
    response_model=BuyerPoRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Capture the buyer's PO by hand and compare it with the quotation",
    openapi_extra=screens("SO-03", "SO-02h"),
)
async def create_buyer_po(
    sales_order_id: uuid.UUID,
    body: BuyerPoCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
    idempotency_key: IdemKey = None,
) -> BuyerPoRead:
    """A new capture (the buyer's revised PO) replaces the current one; its differences start
    undecided."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(sales_order_id, body),
        model=BuyerPoRead,
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    "/extract",
    response_model=BuyerPoRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE, Depends(require_ai(AIFeature.DOCUMENT_READING))],
    summary="Read the buyer's PO document with AI (evidence on every value) and compare it",
    openapi_extra=screens("SO-03", "SO-02h"),
)
async def extract_buyer_po(
    sales_order_id: uuid.UUID, body: BuyerPoExtract, response: Response, service: Service
) -> BuyerPoRead:
    """The document must be on the sales order and rendered. Every value carries its quote,
    page and box; the capture waits for a person to check it before the order is confirmed."""
    result = await service.extract(sales_order_id, body)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.get(
    ITEM,
    response_model=BuyerPoRead,
    dependencies=READ,
    summary="A capture of the buyer's PO with its evidence and differences",
    openapi_extra=screens("SO-02h"),
)
async def get_buyer_po(
    sales_order_id: uuid.UUID, buyer_po_id: uuid.UUID, response: Response, service: Service
) -> BuyerPoRead:
    result = await service.get(sales_order_id, buyer_po_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.patch(
    ITEM,
    response_model=BuyerPoRead,
    dependencies=WRITE,
    summary="Correct or confirm the current capture; compared again",
    openapi_extra=screens("SO-02h"),
)
async def update_buyer_po(
    sales_order_id: uuid.UUID,
    buyer_po_id: uuid.UUID,
    body: BuyerPoUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> BuyerPoRead:
    """Decisions on differences that are still the same are kept."""
    result = await service.update(
        sales_order_id, buyer_po_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.post(
    f"{ITEM}/decisions",
    response_model=BuyerPoRead,
    dependencies=WRITE,
    summary="Accept differences as in the PO, or send them back to the buyer to amend",
    openapi_extra=screens("SO-02h"),
)
async def decide_buyer_po_differences(
    sales_order_id: uuid.UUID,
    buyer_po_id: uuid.UUID,
    body: BuyerPoDecisions,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> BuyerPoRead:
    result = await service.decide(
        sales_order_id, buyer_po_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 990
