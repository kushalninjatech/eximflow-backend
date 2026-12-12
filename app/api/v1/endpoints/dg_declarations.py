"""The dangerous goods declaration of a shipment (SHP-20, ADR 0352): the products' current DG data
with what a person adds for the declaration. The DGD itself is generated through the document
engine (`POST /documents/generate {type: DGD}`), which needs a complete declaration. The `ETag` is
the declaration's version; a write needs `If-Match`."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import get_dg_declaration_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.dg_declaration import DgDeclarationRead, DgDeclarationWrite
from app.services.dg_declaration_service import DgDeclarationService

router = APIRouter(prefix="/shipments", tags=["shipments"])

Service = Annotated[DgDeclarationService, Depends(get_dg_declaration_service)]


@router.get(
    "/{shipment_id}/dg-declaration",
    operation_id="get_dg_declaration",
    response_model=DgDeclarationRead,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="The shipment's dangerous goods declaration",
    description=(
        "One line per shipment line whose product is dangerous goods, with the product's current"
        " DG data (read fresh, never copied), the line's packages and gross weight, the"
        " containers holding it, and what a person added (technical name, limited quantity, net"
        " quantity); the header (24-hour emergency contact, signatory, place of signing, packing"
        " certificate) and `missing`: what must be filled in before the DGD can be generated."
        " Created as a draft on the first read. A shipment without a DG line answers 409"
        " `no_dg_lines`."
    ),
    openapi_extra=screens("SHP-20"),
)
async def get_dg_declaration(
    shipment_id: uuid.UUID, response: Response, service: Service
) -> DgDeclarationRead:
    result = await service.get(shipment_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.put(
    "/{shipment_id}/dg-declaration",
    operation_id="put_dg_declaration",
    response_model=DgDeclarationRead,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Fill in the dangerous goods declaration",
    description=(
        "Send any subset of the header fields and line details; `null` or a blank text clears a"
        " field. Needs `If-Match` (428 without, 412 when stale). A final declaration (its DGD was"
        " generated) needs `revision_reason` (422 `revision_reason_required`) and returns to"
        " `draft`; the next DGD is a new version of the same document. A line that is not one of"
        " the shipment's DG lines answers 422 `dg_line_unknown`; a net quantity without a mass or"
        " volume unit 422 `dg_line_invalid`; a shipment without a DG line 409 `no_dg_lines`."
    ),
    openapi_extra=screens("SHP-20"),
)
async def put_dg_declaration(
    shipment_id: uuid.UUID,
    body: DgDeclarationWrite,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> DgDeclarationRead:
    result = await service.put(shipment_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1330
