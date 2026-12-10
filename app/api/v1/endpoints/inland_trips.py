"""Inland trips of a shipment: the truck or rail legs before and after the main carriage
(ADR 0350). `If-Match` carries the trip's own version."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, get_inland_trip_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.inland_trip import InlandTripCreate, InlandTripRead, InlandTripUpdate
from app.services.idempotency_service import IdempotencyService
from app.services.inland_trip_service import InlandTripService

router = APIRouter(prefix="/shipments", tags=["shipments"])

Service = Annotated[InlandTripService, Depends(get_inland_trip_service)]
SCREENS = screens("SHP-18", "SHP-03a")


@router.get(
    "/{shipment_id}/trips",
    operation_id="list_trips",
    response_model=list[InlandTripRead],
    dependencies=[Depends(require(Permission.TRADE_READ))],
    summary="List the inland trips of a shipment",
    description="Cancelled trips included, soonest planned departure first.",
    openapi_extra=SCREENS,
)
async def list_trips(shipment_id: uuid.UUID, service: Service) -> list[InlandTripRead]:
    return await service.list_trips(shipment_id)


@router.post(
    "/{shipment_id}/trips",
    operation_id="create_trip",
    response_model=InlandTripRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Record an inland trip",
    openapi_extra=SCREENS,
)
async def create_trip(
    shipment_id: uuid.UUID,
    body: InlandTripCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)],
    idempotency_key: Annotated[str | None, Header()] = None,
) -> InlandTripRead:
    trip = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create_trip(shipment_id, body),
        model=InlandTripRead,
    )
    response.headers["ETag"] = etag_for(trip.version)
    return trip


@router.patch(
    "/{shipment_id}/trips/{trip_id}",
    operation_id="update_trip",
    response_model=InlandTripRead,
    dependencies=[Depends(require(Permission.TRADE_WRITE))],
    summary="Change an inland trip or move it along",
    description="Status flow: planned, dispatched, in transit, delivered; any trip that is not"
    " delivered or cancelled can be cancelled (say why in `notes`). Needs `If-Match`.",
    openapi_extra=SCREENS,
)
async def update_trip(
    shipment_id: uuid.UUID,
    trip_id: uuid.UUID,
    body: InlandTripUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> InlandTripRead:
    trip = await service.update_trip(
        shipment_id, trip_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(trip.version)
    return trip


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1240
