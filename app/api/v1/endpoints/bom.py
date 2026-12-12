"""Bill-of-materials endpoints (PRD-03 BOM tab, ADR 0730) — thin."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import get_bom_service, require
from app.api.screens import screens
from app.core.http import etag_for
from app.core.permissions import Permission
from app.schemas.bom import BomRead, BomRevisionList, BomWrite
from app.services.bom_service import BomService

router = APIRouter(prefix="/products", tags=["products"])

READ = [Depends(require(Permission.MASTER_READ))]
WRITE = [Depends(require(Permission.MASTER_WRITE))]
SCREENS = screens("PRD-03")


@router.get(
    "/{product_id}/bom",
    response_model=BomRead,
    dependencies=READ,
    summary="The product's active bill of materials (404 `bom_not_found` when it has none)",
    openapi_extra=SCREENS,
)
async def get_bom(
    product_id: uuid.UUID,
    response: Response,
    service: BomService = Depends(get_bom_service),
) -> BomRead:
    bom = await service.get(product_id)
    response.headers["ETag"] = etag_for(bom.revision)
    return bom


@router.put(
    "/{product_id}/bom",
    response_model=BomRead,
    dependencies=WRITE,
    summary="Save the whole bill of materials as a new revision (the previous one is kept)",
    openapi_extra=SCREENS,
)
async def put_bom(
    product_id: uuid.UUID,
    body: BomWrite,
    response: Response,
    if_match: Annotated[
        str | None,
        Header(description="The ETag of the active revision; not needed for the first save."),
    ] = None,
    service: BomService = Depends(get_bom_service),
) -> BomRead:
    bom = await service.replace(product_id, body, if_match)
    response.headers["ETag"] = etag_for(bom.revision)
    return bom


@router.delete(
    "/{product_id}/bom",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=WRITE,
    summary="Retire the active bill of materials (its revisions stay readable)",
    openapi_extra=SCREENS,
)
async def delete_bom(
    product_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: BomService = Depends(get_bom_service),
) -> None:
    await service.retire(product_id, if_match)


@router.get(
    "/{product_id}/bom/revisions",
    response_model=BomRevisionList,
    dependencies=READ,
    summary="Every revision of the product's bill of materials, newest first",
    openapi_extra=SCREENS,
)
async def list_bom_revisions(
    product_id: uuid.UUID,
    service: BomService = Depends(get_bom_service),
) -> BomRevisionList:
    return await service.revisions(product_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1690
