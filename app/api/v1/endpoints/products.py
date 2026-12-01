"""Product endpoints — thin."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_product_service, require
from app.api.screens import screens
from app.core.constants import ProductCategory
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.product import DGInfoRead, DGInfoWrite, ProductCreate, ProductRead, ProductUpdate
from app.services.idempotency_service import IdempotencyService
from app.services.product_service import ProductService

router = APIRouter(prefix="/products", tags=["products"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]


@router.get(
    "",
    response_model=Page[ProductRead],
    dependencies=READ,
    openapi_extra=screens("PRD-01", "PRD-02", "PRD-03", "PRD-03a"),
)
async def list_products(
    category: ProductCategory | None = None,
    is_dg: bool | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived products (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: ProductService = Depends(get_product_service),
) -> Page[ProductRead]:
    return await service.list(
        category=category,
        is_dg=is_dg,
        q=q,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=ProductRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("PRD-01", "PRD-02", "PRD-03", "PRD-03a"),
)
async def create_product(
    body: ProductCreate,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: ProductService = Depends(get_product_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> ProductRead:
    product = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ProductRead,
    )
    response.headers["ETag"] = etag_for(product.version)
    return product


@router.get(
    "/{product_id}",
    response_model=ProductRead,
    dependencies=READ,
    openapi_extra=screens("PRD-01", "PRD-02", "PRD-03", "PRD-03a"),
)
async def get_product(
    product_id: uuid.UUID,
    response: Response,
    service: ProductService = Depends(get_product_service),
) -> ProductRead:
    product = await service.get(product_id)
    response.headers["ETag"] = etag_for(product.version)
    return product


@router.patch(
    "/{product_id}",
    response_model=ProductRead,
    dependencies=WRITE,
    openapi_extra=screens("PRD-01", "PRD-02", "PRD-03", "PRD-03a"),
)
async def update_product(
    product_id: uuid.UUID,
    body: ProductUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: ProductService = Depends(get_product_service),
) -> ProductRead:
    product = await service.update(product_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(product.version)
    return product


@router.delete(
    "/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Archive a product (409 lists the open orders and shipments that use it)",
    openapi_extra=screens("PRD-01", "PRD-02", "PRD-03", "PRD-03a"),
)
async def delete_product(
    product_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: ProductService = Depends(get_product_service),
) -> None:
    await service.delete(product_id, expected_version=parse_if_match(if_match))


@router.post(
    "/{product_id}/restore",
    response_model=ProductRead,
    dependencies=WRITE,
    summary="Restore an archived product",
    openapi_extra=screens("PRD-01", "PRD-02", "PRD-03", "PRD-03a"),
)
async def restore_product(
    product_id: uuid.UUID,
    response: Response,
    service: ProductService = Depends(get_product_service),
) -> ProductRead:
    product = await service.restore(product_id)
    response.headers["ETag"] = etag_for(product.version)
    return product


@router.get(
    "/{product_id}/dangerous-goods",
    response_model=DGInfoRead,
    dependencies=READ,
    openapi_extra=screens("PRD-03d"),
)
async def get_dangerous_goods(
    product_id: uuid.UUID, service: ProductService = Depends(get_product_service)
) -> DGInfoRead:
    return await service.get_dg(product_id)


@router.put(
    "/{product_id}/dangerous-goods",
    response_model=DGInfoRead,
    dependencies=WRITE,
    openapi_extra=screens("PRD-03d"),
)
async def put_dangerous_goods(
    product_id: uuid.UUID,
    body: DGInfoWrite,
    service: ProductService = Depends(get_product_service),
) -> DGInfoRead:
    return await service.put_dg(product_id, body)
