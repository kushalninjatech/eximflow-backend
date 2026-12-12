"""Outbound webhooks for customers (SET-20, ADR 0147): subscriptions, the event catalogue, the
delivery log, redelivery and a test event. (Inbound provider webhooks are `/webhooks/*`.)"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_outbound_webhook_service, require
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.platform_constants import WebhookDeliveryStatus
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.schemas.platform_access import (
    WebhookDeliveryDetail,
    WebhookDeliveryRead,
    WebhookEventTypeRead,
    WebhookRotate,
    WebhookSubscriptionCreate,
    WebhookSubscriptionRead,
    WebhookSubscriptionSecret,
    WebhookSubscriptionUpdate,
)
from app.services.webhooks.service import WebhookService, event_catalogue

router = APIRouter(tags=["webhook-subscriptions"])
HOOKS = screens("SET-20")
manager = require(Permission.INTEGRATIONS_MANAGE)
READ = [Depends(manager)]
WRITE = [Depends(sensitive_action_limit("webhooks"))]
Service = Annotated[WebhookService, Depends(get_outbound_webhook_service)]


@router.get(
    "/webhook-events",
    response_model=list[WebhookEventTypeRead],
    dependencies=[Depends(require(Permission.TENANT_READ))],
    summary="List the events webhooks can send",
    openapi_extra=HOOKS,
)
async def list_webhook_events() -> list[WebhookEventTypeRead]:
    """Each event, what a subscription's role needs to receive it, and a sample of its `data`."""
    return event_catalogue()


@router.get(
    "/webhook-subscriptions",
    response_model=Page[WebhookSubscriptionRead],
    dependencies=READ,
    summary="List webhook subscriptions",
    openapi_extra=HOOKS,
)
async def list_webhook_subscriptions(
    service: Service,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[WebhookSubscriptionRead]:
    return await service.list(include_archived=include_archived, cursor=cursor, limit=limit)


@router.post(
    "/webhook-subscriptions",
    response_model=WebhookSubscriptionSecret,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Create a webhook subscription",
    openapi_extra=HOOKS,
)
async def create_webhook_subscription(
    body: WebhookSubscriptionCreate,
    response: Response,
    service: Service,
    current: CurrentUser = Depends(manager),
) -> WebhookSubscriptionSecret:
    """`secret` (shown once) signs every delivery. Payloads are filtered through `role` or
    `custom_role_id` (default viewer: no costs, margins or suppliers)."""
    sub = await service.create(current, body)
    response.headers["ETag"] = etag_for(sub.version)
    response.headers["Cache-Control"] = "no-store"
    return sub


@router.get(
    "/webhook-subscriptions/{webhook_subscription_id}",
    response_model=WebhookSubscriptionRead,
    dependencies=READ,
    summary="Get a webhook subscription",
    openapi_extra=HOOKS,
)
async def get_webhook_subscription(
    webhook_subscription_id: uuid.UUID, response: Response, service: Service
) -> WebhookSubscriptionRead:
    sub = await service.get(webhook_subscription_id)
    response.headers["ETag"] = etag_for(sub.version)
    return sub


@router.patch(
    "/webhook-subscriptions/{webhook_subscription_id}",
    response_model=WebhookSubscriptionRead,
    dependencies=WRITE,
    summary="Change a webhook subscription",
    openapi_extra=HOOKS,
)
async def update_webhook_subscription(
    webhook_subscription_id: uuid.UUID,
    body: WebhookSubscriptionUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
    current: CurrentUser = Depends(manager),
) -> WebhookSubscriptionRead:
    sub = await service.update(
        current, webhook_subscription_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(sub.version)
    return sub


@router.delete(
    "/webhook-subscriptions/{webhook_subscription_id}",
    response_model=WebhookSubscriptionRead,
    dependencies=[*WRITE, Depends(manager)],
    summary="Archive a webhook subscription",
    openapi_extra=HOOKS,
)
async def archive_webhook_subscription(
    webhook_subscription_id: uuid.UUID, service: Service
) -> WebhookSubscriptionRead:
    """Stops deliveries for good (queued ones are cancelled); the delivery log stays."""
    return await service.archive(webhook_subscription_id)


@router.post(
    "/webhook-subscriptions/{webhook_subscription_id}/rotate-secret",
    response_model=WebhookSubscriptionSecret,
    dependencies=[*WRITE, Depends(manager)],
    summary="Rotate a webhook subscription's signing secret",
    openapi_extra=HOOKS,
)
async def rotate_webhook_secret(
    webhook_subscription_id: uuid.UUID,
    body: WebhookRotate,
    response: Response,
    service: Service,
) -> WebhookSubscriptionSecret:
    """The new secret is shown once; the old one also signs deliveries for `overlap_hours`."""
    sub = await service.rotate_secret(webhook_subscription_id, body)
    response.headers["Cache-Control"] = "no-store"
    return sub


@router.post(
    "/webhook-subscriptions/{webhook_subscription_id}/enable",
    response_model=WebhookSubscriptionRead,
    dependencies=[*WRITE, Depends(manager)],
    summary="Enable a webhook subscription",
    openapi_extra=HOOKS,
)
async def enable_webhook_subscription(
    webhook_subscription_id: uuid.UUID, service: Service
) -> WebhookSubscriptionRead:
    """Also after it was turned off for failing: its failure count starts again. Missed events
    can be redelivered from the delivery log."""
    return await service.set_enabled(webhook_subscription_id, enabled=True)


@router.post(
    "/webhook-subscriptions/{webhook_subscription_id}/disable",
    response_model=WebhookSubscriptionRead,
    dependencies=[*WRITE, Depends(manager)],
    summary="Disable a webhook subscription",
    openapi_extra=HOOKS,
)
async def disable_webhook_subscription(
    webhook_subscription_id: uuid.UUID, service: Service
) -> WebhookSubscriptionRead:
    return await service.set_enabled(webhook_subscription_id, enabled=False)


@router.post(
    "/webhook-subscriptions/{webhook_subscription_id}/test",
    response_model=WebhookDeliveryRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[*WRITE, Depends(manager)],
    summary="Send a test event",
    openapi_extra=HOOKS,
)
async def test_webhook_subscription(
    webhook_subscription_id: uuid.UUID, service: Service
) -> WebhookDeliveryRead:
    return await service.send_test(webhook_subscription_id)


@router.get(
    "/webhook-subscriptions/{webhook_subscription_id}/deliveries",
    response_model=Page[WebhookDeliveryRead],
    dependencies=READ,
    summary="List a webhook subscription's deliveries",
    openapi_extra=HOOKS,
)
async def list_webhook_deliveries(
    webhook_subscription_id: uuid.UUID,
    service: Service,
    status_: Annotated[WebhookDeliveryStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[WebhookDeliveryRead]:
    """Newest first, with the status of each and its last answer."""
    return await service.deliveries(
        webhook_subscription_id, status=status_, cursor=cursor, limit=limit
    )


@router.get(
    "/webhook-deliveries/{webhook_delivery_id}",
    response_model=WebhookDeliveryDetail,
    dependencies=READ,
    summary="Get a webhook delivery",
    openapi_extra=HOOKS,
)
async def get_webhook_delivery(
    webhook_delivery_id: uuid.UUID, service: Service
) -> WebhookDeliveryDetail:
    """The payload sent and every attempt (status code, time taken, the start of the answer)."""
    return await service.delivery(webhook_delivery_id)


@router.post(
    "/webhook-deliveries/{webhook_delivery_id}/redeliver",
    response_model=WebhookDeliveryRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[*WRITE, Depends(manager)],
    summary="Redeliver a webhook event",
    openapi_extra=HOOKS,
)
async def redeliver_webhook(
    webhook_delivery_id: uuid.UUID, service: Service
) -> WebhookDeliveryRead:
    """Sends the same event again (same `webhook-id`) as a new delivery."""
    return await service.redeliver(webhook_delivery_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 70
