"""Editable shipping instructions (SHP-13, ADR 0353): the shipment's SI draft, master data plus a
person's corrections. The SI document is drafted from it through the document engine
(`POST /documents/generate {type: SI}`) and sent with the existing send endpoint. The `ETag` is
the draft's version; a write needs `If-Match`."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import get_si_draft_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.si_draft import ShippingInstructionsRead, ShippingInstructionsWrite
from app.services.si_draft_service import SiDraftService

router = APIRouter(prefix="/shipments", tags=["shipments"])

Service = Annotated[SiDraftService, Depends(get_si_draft_service)]


@router.get(
    "/{shipment_id}/shipping-instructions",
    operation_id="get_shipping_instructions",
    response_model=ShippingInstructionsRead,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="The shipping instructions: master data with corrections",
    description=(
        "Master-data values merged with a person's corrections, the cargo and container rows"
        " from the shipment, `edited_fields` and `master_values` (what master data says for each"
        ' edited field, for "reset to master data"), and where the draft stands: `draft`'
        " (edited since the last SI document), `drafted`, `sent`. Created on the first read."
        " Master values are built like the SI document's: a shipment with no cargo lines answers"
        " 409 `no_lines`, one with mixed line currencies 409 `mixed_currency`."
    ),
    openapi_extra=screens("SHP-13"),
)
async def get_shipping_instructions(
    shipment_id: uuid.UUID, response: Response, service: Service
) -> ShippingInstructionsRead:
    result = await service.get(shipment_id)
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.put(
    "/{shipment_id}/shipping-instructions",
    operation_id="put_shipping_instructions",
    response_model=ShippingInstructionsRead,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Correct the shipping instructions",
    description=(
        "Send any subset of the editable fields (others are refused, 422). A value equal to"
        " master data removes the edit; `null` clears an optional field. Content problems answer"
        " 422 `si_field_invalid` with the `field`. Needs `If-Match` (428 without, 412 when stale)."
        " After the SI document was drafted or sent, a change makes the draft `draft` again: the"
        " next send is a new message."
    ),
    openapi_extra=screens("SHP-13"),
)
async def put_shipping_instructions(
    shipment_id: uuid.UUID,
    body: ShippingInstructionsWrite,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> ShippingInstructionsRead:
    result = await service.put(shipment_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1300
