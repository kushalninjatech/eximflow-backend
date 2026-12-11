"""Split a shipment and merge shipments (SHP-17, ADR 0351). Thin: the service decides."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, get_shipment_split_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.problem_codes import problems
from app.core.problem_codes.shipment_split import (
    LINE_PACKED,
    LINE_RESERVED,
    MERGE_HAS_CHILDREN,
    MERGE_INCOMPATIBLE,
    MERGE_SOURCE_NOT_PLANNING,
    SHIPMENT_NOT_SPLITTABLE,
    SPLIT_QUANTITY_INVALID,
    SPLIT_TAKES_EVERYTHING,
)
from app.schemas.shipment_split import (
    ShipmentMergeRequest,
    ShipmentMergeResult,
    ShipmentSplitRequest,
    ShipmentSplitResult,
)
from app.services.idempotency_service import IdempotencyService
from app.services.shipment_split_service import ShipmentSplitService

router = APIRouter(prefix="/shipments", tags=["shipments"])

Service = Annotated[ShipmentSplitService, Depends(get_shipment_split_service)]
Idempotency = Annotated[IdempotencyService, Depends(get_idempotency_service)]


@router.post(
    "/merge",
    operation_id="merge_shipments",
    response_model=ShipmentMergeResult,
    summary="Merge planning shipments of one buyer into another shipment",
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    openapi_extra={
        **screens("SHP-17", "SHP-22"),
        **problems(
            SHIPMENT_NOT_SPLITTABLE,
            MERGE_SOURCE_NOT_PLANNING,
            MERGE_INCOMPATIBLE,
            MERGE_HAS_CHILDREN,
            LINE_PACKED,
            LINE_RESERVED,
        ),
    },
)
async def merge_shipments(
    body: ShipmentMergeRequest,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Idempotency,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ShipmentMergeResult:
    """Append the cargo lines of `from_shipment_ids` to `into_shipment_id` (numbered after its
    last line) and cancel each source with the reason, pointing it at the target. Sources must be
    in planning, with the same customer, consignee, trade direction, currency, Incoterm and legal
    entity as the target (one currency across all of them), and no booking, container,
    document, open task or export licence drawdown; their lines must be unpacked and hold no
    lot allocation. `into_version` is the target's version you last saw (412 when it changed)."""
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_200_OK,
        call=lambda: service.merge(body),
        model=ShipmentMergeResult,
    )
    response.headers["ETag"] = etag_for(result.shipment.version)
    return result


@router.post(
    "/{shipment_id}/split",
    operation_id="split_shipment",
    response_model=ShipmentSplitResult,
    status_code=status.HTTP_201_CREATED,
    summary="Split cargo lines of a shipment off into a new shipment",
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    openapi_extra={
        **screens("SHP-17", "SHP-22"),
        **problems(
            SHIPMENT_NOT_SPLITTABLE,
            LINE_PACKED,
            LINE_RESERVED,
            SPLIT_QUANTITY_INVALID,
            SPLIT_TAKES_EVERYTHING,
        ),
    },
)
async def split_shipment(
    shipment_id: uuid.UUID,
    body: ShipmentSplitRequest,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Idempotency,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> ShipmentSplitResult:
    """Move the chosen lines, whole or part of their quantity, to a new planning shipment that
    copies the source's parties, route, terms and sales order link. A part takes its share of
    packages, weights, volume and value; the rest stays on the source. A line to move must be
    unpacked and hold no lot allocation or export licence drawdown (409 `line_reserved`). Needs
    `If-Match` with the source's ETag. The response's ETag is the new shipment's."""
    expected = parse_if_match(if_match)
    result = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.split(shipment_id, body, expected_version=expected),
        model=ShipmentSplitResult,
    )
    response.headers["ETag"] = etag_for(result.created.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1320
