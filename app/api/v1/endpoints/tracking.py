"""Live tracking and exception plans of a shipment — thin: validate, call the service, return.

Subscribing records the wish; the worker registers it with the provider (no provider calls here).
Exception plans show freight alternatives (our costs), so reading them needs cost access.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response, status

from app.api.deps import (
    get_exception_planner_service,
    get_tracking_service,
    require,
    require_cost_access,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.tracking import (
    ExceptionChoose,
    ExceptionPlanRequest,
    ShipmentExceptionRead,
    ShipmentTracking,
    TrackingSubscribe,
    TrackingSubscriptionRead,
)
from app.services.exception_planner_service import ExceptionPlannerService
from app.services.tracking_service import TrackingService

router = APIRouter(prefix="/shipments", tags=["tracking"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
COSTS = [Depends(require(Permission.TRADE_READ)), Depends(require_cost_access)]

Tracking = Annotated[TrackingService, Depends(get_tracking_service)]
Planner = Annotated[ExceptionPlannerService, Depends(get_exception_planner_service)]


@router.get(
    "/{shipment_id}/tracking",
    response_model=ShipmentTracking,
    dependencies=READ,
    openapi_extra=screens("SHP-03h"),
)
async def get_tracking(shipment_id: uuid.UUID, service: Tracking) -> ShipmentTracking:
    return await service.tracking(shipment_id)


@router.get(
    "/{shipment_id}/tracking/subscriptions",
    response_model=list[TrackingSubscriptionRead],
    dependencies=READ,
    openapi_extra=screens("SHP-03h"),
)
async def list_subscriptions(
    shipment_id: uuid.UUID, service: Tracking
) -> list[TrackingSubscriptionRead]:
    return await service.list_subscriptions(shipment_id)


@router.post(
    "/{shipment_id}/tracking/subscriptions",
    response_model=TrackingSubscriptionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    openapi_extra=screens("SHP-03h"),
)
async def subscribe(
    shipment_id: uuid.UUID, body: TrackingSubscribe, service: Tracking
) -> TrackingSubscriptionRead:
    return await service.subscribe(shipment_id, body)


@router.delete(
    "/{shipment_id}/tracking/subscriptions/{subscription_id}",
    response_model=TrackingSubscriptionRead,
    dependencies=WRITE,
    openapi_extra=screens("SHP-03h"),
)
async def unsubscribe(
    shipment_id: uuid.UUID, subscription_id: uuid.UUID, service: Tracking
) -> TrackingSubscriptionRead:
    return await service.unsubscribe(shipment_id, subscription_id)


@router.get(
    "/{shipment_id}/exceptions",
    response_model=list[ShipmentExceptionRead],
    dependencies=COSTS,
    openapi_extra=screens("SHP-03h"),
)
async def list_exceptions(shipment_id: uuid.UUID, service: Planner) -> list[ShipmentExceptionRead]:
    return await service.list(shipment_id)


@router.post(
    "/{shipment_id}/exceptions/plan",
    response_model=ShipmentExceptionRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE, Depends(require_cost_access)],
    openapi_extra=screens("SHP-03h"),
)
async def plan_exception(
    shipment_id: uuid.UUID, body: ExceptionPlanRequest, response: Response, service: Planner
) -> ShipmentExceptionRead:
    plan = await service.plan(shipment_id, body)
    response.headers["ETag"] = etag_for(plan.version)
    return plan


@router.get(
    "/{shipment_id}/exceptions/{exception_id}",
    response_model=ShipmentExceptionRead,
    dependencies=COSTS,
    openapi_extra=screens("SHP-03h"),
)
async def get_exception(
    shipment_id: uuid.UUID, exception_id: uuid.UUID, response: Response, service: Planner
) -> ShipmentExceptionRead:
    plan = await service.get(shipment_id, exception_id)
    response.headers["ETag"] = etag_for(plan.version)
    return plan


@router.post(
    "/{shipment_id}/exceptions/{exception_id}/choose",
    response_model=ShipmentExceptionRead,
    dependencies=[*WRITE, Depends(require_cost_access)],
    openapi_extra=screens("SHP-03h"),
)
async def choose_option(
    shipment_id: uuid.UUID,
    exception_id: uuid.UUID,
    body: ExceptionChoose,
    response: Response,
    service: Planner,
    if_match: Annotated[str | None, Header()] = None,
) -> ShipmentExceptionRead:
    plan = await service.choose(
        shipment_id,
        exception_id,
        body,
        expected_version=parse_if_match(if_match) if if_match is not None else None,
    )
    response.headers["ETag"] = etag_for(plan.version)
    return plan


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 340
