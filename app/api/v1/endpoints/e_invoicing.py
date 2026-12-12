"""E-invoicing scope of a legal entity (SET-03, SET-18; ADR 0230): which of its pack's schemes the entity
is in scope of. Thin: the service decides."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Path, Response

from app.api.deps import get_e_invoicing_service, require
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.e_invoicing import EInvoiceScopeList, EInvoiceScopeRead, EInvoiceScopeWrite
from app.services.e_invoicing_service import EInvoicingService

router = APIRouter(tags=["entities"])

SchemeCode = Annotated[str, Path(min_length=1, max_length=32)]


@router.get(
    "/entities/{entity_id}/e-invoicing",
    response_model=EInvoiceScopeList,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    operation_id="list_entity_e_invoicing",
    summary="The e-invoicing schemes of the entity's country and whether it is in scope",
)
async def list_entity_e_invoicing(
    entity_id: uuid.UUID, service: EInvoicingService = Depends(get_e_invoicing_service)
) -> EInvoiceScopeList:
    """Every scheme in force today, with its phases; `in_scope` is null until answered."""
    return await service.list(entity_id)


@router.put(
    "/entities/{entity_id}/e-invoicing/{scheme_code}",
    response_model=EInvoiceScopeRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    summary="State whether the entity is in scope of an e-invoicing scheme",
)
async def put_entity_e_invoicing(
    entity_id: uuid.UUID,
    scheme_code: SchemeCode,
    body: EInvoiceScopeWrite,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: EInvoicingService = Depends(get_e_invoicing_service),
) -> EInvoiceScopeRead:
    """`If-Match` is required to change an answer already given (not to give the first)."""
    expected = parse_if_match(if_match) if if_match is not None else None
    item = await service.put(entity_id, scheme_code, body, expected_version=expected)
    if item.version is not None:
        response.headers["ETag"] = etag_for(item.version)
    return item


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1080
