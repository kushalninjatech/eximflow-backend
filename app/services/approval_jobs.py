"""Background jobs for approvals and the outbox, independent of Celery (testable directly).

- `fan_out_outbox` / `fan_out_expiry`: find tenants with due work through the SECURITY DEFINER
  lookups (tenant ids only, ADR 0009) and enqueue one tenant task each.
- `dispatch_outbox` / `expire_approvals`: the per-tenant bodies, inside that tenant's RLS session.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import time as _time
from datetime import timedelta

from app.clients.channels.base import MessagingSender as ActionSender
from app.clients.messaging.base import MessagingSender
from app.clients.queue.base import TaskQueue
from app.clients.ratelimit.base import RateLimiter
from app.core import clock
from app.core.config import Settings
from app.core.constants import TaskQueueName
from app.db.session import SessionMaker, system_session
from app.repositories.approval import approval_repositories
from app.repositories.reliability import TimerRepository
from app.services.approval_service import ApprovalService
from app.services.outbox_dispatcher import (
    DispatchReport,
    DispatchSettings,
    OutboxDispatcher,
    system_context,
    tenants_with_due_outbox,
)

DISPATCH_TASK = "eximflow.outbox.dispatch_tenant"
EXPIRE_TASK = "eximflow.approvals.expire_tenant"


def dispatch_settings(settings: Settings) -> DispatchSettings:
    return DispatchSettings(
        batch_size=settings.outbox_batch_size,
        lease=timedelta(seconds=settings.outbox_lease_s),
        max_attempts=settings.outbox_max_attempts,
        backoff_base_s=settings.outbox_backoff_base_s,
        backoff_cap_s=settings.outbox_backoff_cap_s,
        quiet_start=_time(settings.outbox_quiet_hours_start, 0),
        quiet_end=_time(settings.outbox_quiet_hours_end, 0),
        rate_limit=settings.outbox_recipient_rate_limit,
        rate_window_s=settings.outbox_recipient_rate_window_s,
        app_link_domains=frozenset(d.lower() for d in settings.app_link_domains),
    )


async def fan_out_outbox(sessions: SessionMaker, queue: TaskQueue, *, max_tenants: int) -> int:
    tenants = await tenants_with_due_outbox(sessions, now=clock.now(), max_tenants=max_tenants)
    for tenant_id in tenants:
        await queue.enqueue(
            DISPATCH_TASK, system_context(tenant_id), {}, queue=TaskQueueName.INTEGRATIONS
        )
    return len(tenants)


async def fan_out_expiry(sessions: SessionMaker, queue: TaskQueue, *, max_tenants: int) -> int:
    async with system_session(sessions) as session:
        tenants = await TimerRepository(session).tenants_with_due(
            now=clock.now(), max_tenants=max_tenants
        )
    for tenant_id in tenants:
        await queue.enqueue(EXPIRE_TASK, system_context(tenant_id), {})
    return len(tenants)


async def dispatch_outbox(
    sessions: SessionMaker,
    tenant_id: uuid.UUID,
    *,
    sender: MessagingSender,
    limiter: RateLimiter,
    settings: Settings,
    actions: Mapping[str, ActionSender] | None = None,
) -> DispatchReport:
    dispatcher = OutboxDispatcher.on_sessions(
        sessions, sender, limiter, settings=dispatch_settings(settings), actions=actions
    )
    return await dispatcher.dispatch_tenant(tenant_id)


async def expire_approvals(sessions: SessionMaker, tenant_id: uuid.UUID) -> int:
    ctx = system_context(tenant_id)
    async with approval_repositories(ctx, sessions) as repos:
        return await ApprovalService(ctx, repos).expire_due()
