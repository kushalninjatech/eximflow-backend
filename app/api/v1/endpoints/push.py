"""Web push: the public key and the caller's own device subscriptions (SH-07, ADR 0432)."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_push_service
from app.api.screens import screens
from app.schemas.push import (
    PushConfigRead,
    PushSubscriptionCreate,
    PushSubscriptionDelete,
    PushSubscriptionRead,
)
from app.services.push_service import PushService

router = APIRouter(tags=["workspace"])

Service = Annotated[PushService, Depends(get_push_service)]


@router.get(
    "/me/push-config",
    response_model=PushConfigRead,
    operation_id="get_push_config",
    summary="Whether push is on and the public key a browser subscribes with",
    openapi_extra=screens("SH-07"),
)
async def get_push_config(service: Service) -> PushConfigRead:
    return service.config()


@router.post(
    "/me/push-subscriptions",
    response_model=PushSubscriptionRead,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_push_subscription",
    summary="Register this browser for push notifications",
    responses={200: {"model": PushSubscriptionRead, "description": "Already registered"}},
    openapi_extra=screens("SH-07"),
)
async def create_push_subscription(
    body: PushSubscriptionCreate, response: Response, service: Service
) -> PushSubscriptionRead:
    read, created = await service.subscribe(body)
    if not created:
        response.status_code = status.HTTP_200_OK
    return read


@router.delete(
    "/me/push-subscriptions",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="delete_push_subscription",
    summary="Stop push notifications on this browser",
    openapi_extra=screens("SH-07"),
)
async def delete_push_subscription(body: PushSubscriptionDelete, service: Service) -> Response:
    await service.unsubscribe(body)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1500
