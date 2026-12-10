"""A product's classifications per country, units, packings and price history (PRD-03b/c/h,
PRD-04; ADR 0082) — thin."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_price_history_service,
    get_product_catalog_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.pricing_constants import PriceHistoryKind
from app.schemas.common import CurrencyCode
from app.schemas.product_catalog import (
    ClassificationRead,
    ClassificationWrite,
    PackingCreate,
    PackingRead,
    PackingUpdate,
    PriceHistoryPage,
    ProductUnitsRead,
    ProductUnitsWrite,
)
from app.services.idempotency_service import IdempotencyService
from app.services.price_history_service import PriceHistoryService
from app.services.product_catalog_service import ProductCatalogService

router = APIRouter(prefix="/products", tags=["products"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]

Service = Annotated[ProductCatalogService, Depends(get_product_catalog_service)]
Country = Annotated[
    str, Path(pattern=r"^[A-Za-z]{2}$", description="ISO 3166-1 alpha-2 country code.")
]
AsOf = Annotated[
    date | None,
    Query(alias="date", description="Pack data (policy, incentive rates) as of this date."),
]

# ---------------------------------------------------------------- classifications


@router.get(
    "/{product_id}/classifications",
    response_model=list[ClassificationRead],
    dependencies=READ,
    summary="National tariff codes of the product in every country it has them",
    openapi_extra=screens("PRD-03b"),
)
async def list_product_classifications(
    product_id: uuid.UUID, service: Service, as_of: AsOf = None
) -> list[ClassificationRead]:
    return await service.list_classifications(product_id, on=as_of)


@router.get(
    "/{product_id}/classifications/{country}",
    response_model=ClassificationRead,
    dependencies=READ,
    summary="The product's tariff codes in one country, with that pack's policy and rates",
    openapi_extra=screens("PRD-03b"),
)
async def get_product_classification(
    product_id: uuid.UUID,
    country: Country,
    response: Response,
    service: Service,
    as_of: AsOf = None,
) -> ClassificationRead:
    read = await service.get_classification(product_id, country, on=as_of)
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.put(
    "/{product_id}/classifications/{country}",
    response_model=ClassificationRead,
    dependencies=WRITE,
    summary="Set the product's tariff codes in one country (validated by its pack)",
    description=(
        "Creates the codes (201, no `If-Match`) or replaces them (200, `If-Match` from the last "
        "read)."
    ),
    responses={201: {"model": ClassificationRead, "description": "Codes created"}},
    openapi_extra=screens("PRD-03b"),
)
async def put_product_classification(
    product_id: uuid.UUID,
    country: Country,
    body: ClassificationWrite,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> ClassificationRead:
    expected = parse_if_match(if_match) if if_match is not None else None
    read, created = await service.put_classification(
        product_id, country, body, expected_version=expected
    )
    if created:
        response.status_code = status.HTTP_201_CREATED
    response.headers["ETag"] = etag_for(read.version)
    return read


# ---------------------------------------------------------------- units


@router.get(
    "/{product_id}/units",
    response_model=ProductUnitsRead,
    dependencies=READ,
    summary="Unit conversions of the product",
    openapi_extra=screens("PRD-03c"),
)
async def get_product_units(
    product_id: uuid.UUID, response: Response, service: Service
) -> ProductUnitsRead:
    read = await service.get_units(product_id)
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.put(
    "/{product_id}/units",
    response_model=ProductUnitsRead,
    dependencies=WRITE,
    summary="Replace the product's unit conversions (the product's If-Match)",
    openapi_extra=screens("PRD-03c"),
)
async def put_product_units(
    product_id: uuid.UUID,
    body: ProductUnitsWrite,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> ProductUnitsRead:
    read = await service.put_units(product_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(read.version)
    return read


# ---------------------------------------------------------------- packings


@router.get(
    "/{product_id}/packings",
    response_model=list[PackingRead],
    dependencies=READ,
    summary="Packing configurations of the product (the default first)",
    openapi_extra=screens("PRD-03c", "PRD-04"),
)
async def list_product_packings(
    product_id: uuid.UUID,
    service: Service,
    include_archived: Annotated[
        bool, Query(description="Also list archived packings (workspace admins).")
    ] = False,
) -> list[PackingRead]:
    return await service.list_packings(product_id, include_archived=include_archived)


@router.post(
    "/{product_id}/packings",
    response_model=PackingRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Add a packing configuration",
    openapi_extra=screens("PRD-03c", "PRD-04"),
)
async def create_product_packing(
    product_id: uuid.UUID,
    body: PackingCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> PackingRead:
    packing = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create_packing(product_id, body),
        model=PackingRead,
    )
    response.headers["ETag"] = etag_for(packing.version)
    return packing


@router.get(
    "/{product_id}/packings/{packing_id}",
    response_model=PackingRead,
    dependencies=READ,
    summary="One packing configuration",
    openapi_extra=screens("PRD-03c", "PRD-04"),
)
async def get_product_packing(
    product_id: uuid.UUID, packing_id: uuid.UUID, response: Response, service: Service
) -> PackingRead:
    packing = await service.get_packing(product_id, packing_id)
    response.headers["ETag"] = etag_for(packing.version)
    return packing


@router.patch(
    "/{product_id}/packings/{packing_id}",
    response_model=PackingRead,
    dependencies=WRITE,
    summary="Change a packing configuration",
    openapi_extra=screens("PRD-03c", "PRD-04"),
)
async def update_product_packing(
    product_id: uuid.UUID,
    packing_id: uuid.UUID,
    body: PackingUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> PackingRead:
    packing = await service.update_packing(
        product_id, packing_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(packing.version)
    return packing


@router.delete(
    "/{product_id}/packings/{packing_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a packing (409 while live price lists use it)",
    openapi_extra=screens("PRD-03c", "PRD-04"),
)
async def delete_product_packing(
    product_id: uuid.UUID,
    packing_id: uuid.UUID,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> None:
    await service.archive_packing(product_id, packing_id, expected_version=parse_if_match(if_match))


# ---------------------------------------------------------------- price history


@router.get(
    "/{product_id}/price-history",
    response_model=PriceHistoryPage,
    dependencies=[*READ, Depends(require(Permission.TRADE_READ))],
    summary="Past quotation and order prices of the product, by buyer",
    openapi_extra=screens("PRD-03h"),
)
async def get_product_price_history(
    product_id: uuid.UUID,
    buyer: Annotated[uuid.UUID | None, Query(description="Only this buyer (party id).")] = None,
    currency: CurrencyCode | None = None,
    kind: PriceHistoryKind | None = None,
    priced_from: date | None = None,
    priced_to: date | None = None,
    include_drafts: Annotated[
        bool, Query(description="Also show quotations still in draft.")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: PriceHistoryService = Depends(get_price_history_service),
) -> PriceHistoryPage:
    return await service.history(
        product_id,
        buyer_id=buyer,
        currency=currency,
        kind=kind,
        priced_from=priced_from,
        priced_to=priced_to,
        include_drafts=include_drafts,
        cursor=cursor,
        limit=limit,
    )


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 200
