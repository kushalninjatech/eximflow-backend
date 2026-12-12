"""Price lists (PRL-01..04) and the price lookup for quotation lines (QUO-02), ADR 0083 — thin."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_price_list_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.order_constants import IncotermCode
from app.core.permissions import Permission
from app.core.pricing_constants import PriceListStatus
from app.schemas.common import CurrencyCode, DecimalIn, UnitCode
from app.schemas.pagination import Page
from app.schemas.price_list import (
    BulkUpdate,
    BulkUpdateResult,
    PriceListClone,
    PriceListCreate,
    PriceListDetail,
    PriceListLinesWrite,
    PriceListRead,
    PriceListUpdate,
    PriceLookupQuery,
    PriceLookupRead,
)
from app.services.idempotency_service import IdempotencyService
from app.services.price_list_service import PriceListService

router = APIRouter(prefix="/price-lists", tags=["price-lists"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]
LIST_SCREENS = screens("PRL-01", "PRL-02")

Service = Annotated[PriceListService, Depends(get_price_list_service)]


# Declared before `/{price_list_id}` so "lookup" is never read as an id.
@router.get(
    "/lookup",
    response_model=PriceLookupRead,
    dependencies=READ,
    summary="The price a buyer pays for a product on a date and quantity, and why",
    # The plan's `/price-lists/{id}` row also matches this path (as with `/shipments/timeline`).
    openapi_extra=screens("QUO-02", "PRL-01", "PRL-02"),
)
async def lookup_price(
    service: Service,
    product: Annotated[uuid.UUID, Query(description="Product id.")],
    buyer: Annotated[uuid.UUID | None, Query(description="Buyer (party id).")] = None,
    on: Annotated[date | None, Query(alias="date", description="Default: today.")] = None,
    qty: Annotated[
        DecimalIn | None, Query(gt=0, max_digits=18, decimal_places=4, description="Quantity.")
    ] = None,
    unit: Annotated[
        UnitCode | None, Query(description="Unit of `qty`; default the product's.")
    ] = None,
    packing: Annotated[uuid.UUID | None, Query(description="Packing id.")] = None,
    currency: CurrencyCode | None = None,
    incoterm: IncotermCode | None = None,
) -> PriceLookupRead:
    return await service.lookup(
        PriceLookupQuery(
            product_id=product,
            buyer_id=buyer,
            on=on,
            quantity=Decimal(qty) if qty is not None else None,
            unit=unit,
            packing_id=packing,
            currency=currency,
            incoterm=incoterm,
        )
    )


@router.get(
    "",
    response_model=Page[PriceListRead],
    dependencies=READ,
    summary="Price lists, by name",
    openapi_extra=LIST_SCREENS,
)
async def list_price_lists(
    service: Service,
    status_: Annotated[PriceListStatus | None, Query(alias="status")] = None,
    currency: CurrencyCode | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    buyer: Annotated[uuid.UUID | None, Query(description="Lists naming this buyer.")] = None,
    product: Annotated[uuid.UUID | None, Query(description="Lists with this product.")] = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived price lists (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[PriceListRead]:
    return await service.list(
        status=status_,
        currency=currency,
        q=q,
        buyer_id=buyer,
        product_id=product,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=PriceListDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Create a price list (a draft)",
    openapi_extra=LIST_SCREENS,
)
async def create_price_list(
    body: PriceListCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> PriceListDetail:
    created = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=PriceListDetail,
        reload=service.get,
    )
    response.headers["ETag"] = etag_for(created.version)
    return created


@router.get(
    "/{price_list_id}",
    response_model=PriceListDetail,
    dependencies=READ,
    summary="A price list with its lines and quantity breaks",
    openapi_extra=LIST_SCREENS,
)
async def get_price_list(
    price_list_id: uuid.UUID, response: Response, service: Service
) -> PriceListDetail:
    detail = await service.get(price_list_id)
    response.headers["ETag"] = etag_for(detail.version)
    return detail


@router.patch(
    "/{price_list_id}",
    response_model=PriceListDetail,
    dependencies=WRITE,
    summary="Change a price list's header (name, validity, buyers, status...)",
    openapi_extra=LIST_SCREENS,
)
async def update_price_list(
    price_list_id: uuid.UUID,
    body: PriceListUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> PriceListDetail:
    detail = await service.update(price_list_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(detail.version)
    return detail


@router.delete(
    "/{price_list_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a price list",
    openapi_extra=LIST_SCREENS,
)
async def delete_price_list(
    price_list_id: uuid.UUID,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.delete(price_list_id, expected_version=parse_if_match(if_match))


@router.post(
    "/{price_list_id}/restore",
    response_model=PriceListDetail,
    dependencies=WRITE,
    summary="Restore an archived price list",
    openapi_extra=LIST_SCREENS,
)
async def restore_price_list(
    price_list_id: uuid.UUID, response: Response, service: Service
) -> PriceListDetail:
    detail = await service.restore(price_list_id)
    response.headers["ETag"] = etag_for(detail.version)
    return detail


@router.put(
    "/{price_list_id}/lines",
    response_model=PriceListDetail,
    dependencies=WRITE,
    summary="Replace the price list's lines (grid save)",
    openapi_extra=screens("PRL-02"),
)
async def put_price_list_lines(
    price_list_id: uuid.UUID,
    body: PriceListLinesWrite,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> PriceListDetail:
    detail = await service.put_lines(price_list_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(detail.version)
    return detail


@router.post(
    "/{price_list_id}/bulk-update",
    response_model=BulkUpdateResult,
    dependencies=WRITE,
    summary="Change prices by a percentage or an amount (preview, or apply with If-Match)",
    openapi_extra=screens("PRL-03", "PRL-04"),
)
async def bulk_update_price_list(
    price_list_id: uuid.UUID,
    body: BulkUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> BulkUpdateResult:
    expected = parse_if_match(if_match) if if_match is not None else None
    result = await service.bulk_update(price_list_id, body, expected_version=expected)
    response.headers["ETag"] = etag_for(result.price_list.version)
    return result


@router.post(
    "/{price_list_id}/clone",
    response_model=PriceListDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Clone a price list as a new draft (another currency needs an exchange rate)",
    openapi_extra=screens("PRL-03", "PRL-04"),
)
async def clone_price_list(
    price_list_id: uuid.UUID,
    body: PriceListClone,
    request: Request,
    response: Response,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> PriceListDetail:
    cloned = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.clone(price_list_id, body),
        model=PriceListDetail,
        reload=service.get,
    )
    response.headers["ETag"] = etag_for(cloned.version)
    response.headers["Location"] = f"/api/v1/price-lists/{cloned.id}"
    return cloned


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 230
