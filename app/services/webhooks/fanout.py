"""Domain events -> webhook deliveries, in the transaction of the change (ADR 0147).

An in-transaction event hook (ADR 0076): for each public event a domain event feeds, every active
subscription to it whose role may read it gets a delivery and an outbox item. Rolling back the
change rolls the deliveries back too, so a receiver never hears of something that didn't happen.
The hook appends no events of its own, so it is registered to also see events other hooks write.
"""

from __future__ import annotations

from app.core import clock
from app.core.config import get_settings
from app.core.ids import uuid7_time
from app.core.logging import get_logger
from app.core.platform_constants import WebhookTrigger
from app.core.tenancy import TenantContext
from app.core.webhook_events import (
    BY_SOURCE,
    SOURCE_TYPES,
    blocked_by_cost,
    envelope,
    project,
    readable,
)
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.event_hooks import HookScope
from app.repositories.platform_access import (
    CustomRoleRepository,
    WebhookDeliveryRepository,
    WebhookSubscriptionRepository,
)
from app.repositories.reliability import OutboxRepository
from app.services.webhooks.support import enqueue_delivery, subscription_policy

log = get_logger("webhooks")

HOOK_NAME = "webhooks"


async def fan_out(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> int:
    """Write the deliveries `event` calls for; returns how many."""
    specs = BY_SOURCE.get(event.type, ())
    if not specs:
        return 0
    subscriptions = scope.repo(WebhookSubscriptionRepository)
    roles = scope.repo(CustomRoleRepository)
    deliveries = scope.repo(WebhookDeliveryRepository)
    outbox = scope.repo(OutboxRepository)
    prefix = get_settings().api_v1_prefix
    occurred = uuid7_time(event.id) or clock.now()
    now = clock.now()
    created = 0
    for spec in specs:
        subs = await subscriptions.active_for(spec.key)
        if not subs:
            continue
        cost_bearing = False
        if spec.cost_document and event.subject_id is not None:
            cost_bearing = bool(
                await scope.repo(CostDocumentRepository).cost_bearing([event.subject_id])
            )
        for sub in subs:
            policy = await subscription_policy(roles, sub)
            if not readable(spec, policy) or blocked_by_cost(
                spec, policy, cost_bearing=cost_bearing
            ):
                continue
            data = project(
                spec,
                source_type=event.type,
                subject_id=event.subject_id,
                payload=event.payload or {},
                policy=policy,
                api_prefix=prefix,
            )
            await enqueue_delivery(
                ctx,
                deliveries,
                outbox,
                sub,
                event_id=event.id,
                event_type=spec.key,
                payload=envelope(
                    event_id=event.id,
                    event_type=spec.key,
                    occurred_at=occurred,
                    workspace_id=ctx.tenant_id,
                    data=data,
                ),
                source=WebhookTrigger.EVENT,
                now=now,
            )
            created += 1
    if created:
        log.info("webhook_deliveries_queued", event_type=event.type, count=created)
    return created


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    await fan_out(scope, ctx, event)


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, SOURCE_TYPES, _hook, nested=True)
