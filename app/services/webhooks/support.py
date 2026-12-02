"""What the webhook service, the fan-out hook and the sender share (ADR 0147)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.core import copy
from app.core.access_policy import LOCKED_POLICY, AccessPolicy, custom_role_policy
from app.core.constants import Role
from app.core.platform_constants import (
    WEBHOOK_DELIVER_KIND,
    WebhookDeliveryStatus,
    WebhookTrigger,
)
from app.core.tenancy import TenantContext
from app.models.outbox import OutboxItem
from app.models.platform_access import WebhookDelivery, WebhookSubscription
from app.repositories.platform_access import CustomRoleRepository, WebhookDeliveryRepository
from app.repositories.reliability import OutboxRepository

SUBJECT = "webhook_subscription"
DELIVERY_SUBJECT = "webhook_delivery"


async def subscription_policy(
    roles: CustomRoleRepository, subscription: WebhookSubscription
) -> AccessPolicy:
    """The field policy payloads are filtered through: the subscription's fixed role, or its
    custom role (a role no longer readable fails closed)."""
    if subscription.custom_role_id is not None:
        role = await roles.get(subscription.custom_role_id)
        if role is None or role.archived_at is not None:
            return LOCKED_POLICY
        return custom_role_policy(role.permissions, role.hidden_fields)
    if subscription.role is None or subscription.role == Role.OWNER.value:
        return LOCKED_POLICY
    return AccessPolicy.for_role(Role(subscription.role))


async def enqueue_delivery(
    ctx: TenantContext,
    deliveries: WebhookDeliveryRepository,
    outbox: OutboxRepository,
    subscription: WebhookSubscription,
    *,
    event_id: uuid.UUID,
    event_type: str,
    payload: dict[str, Any],
    source: WebhookTrigger,
    now: datetime,
    requested_by: uuid.UUID | None = None,
    redelivery_of: uuid.UUID | None = None,
) -> WebhookDelivery:
    """A delivery row and the outbox item that carries it (hard rule 4), in the caller's
    transaction: the delivery exists exactly when the change that caused it commits."""
    delivery = await deliveries.add(
        WebhookDelivery(
            tenant_id=ctx.tenant_id,
            subscription_id=subscription.id,
            event_id=event_id,
            event_type=event_type,
            source=source.value,
            payload=payload,
            redelivery_of_id=redelivery_of,
            requested_by=requested_by,
        )
    )
    item = await outbox.enqueue(
        tenant_id=ctx.tenant_id,
        kind=WEBHOOK_DELIVER_KIND,
        payload={
            "delivery_id": str(delivery.id),
            "summary": copy.WEBHOOK_SUMMARY.format(event=event_type, url=subscription.url)[:300],
        },
        idempotency_key=f"webhook-delivery:{delivery.id}",
        now=now,
        subject_type=DELIVERY_SUBJECT,
        subject_id=delivery.id,
    )
    delivery.outbox_item_id = item.id
    await deliveries.flush()
    return delivery


def delivery_status(item: OutboxItem | None, attempts: int) -> WebhookDeliveryStatus:
    if item is None:
        return WebhookDeliveryStatus.CANCELLED
    match item.status:
        case "sent":
            return WebhookDeliveryStatus.SUCCEEDED
        case "failed":
            return WebhookDeliveryStatus.FAILED
        case "cancelled":
            return WebhookDeliveryStatus.CANCELLED
    return WebhookDeliveryStatus.RETRYING if attempts > 0 else WebhookDeliveryStatus.PENDING
