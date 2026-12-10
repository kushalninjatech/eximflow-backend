"""Inbound items for a held workspace are accepted and parked (#730, ADR 0761).

While a workspace is on hold (ADR 0704), an inbound Composio message or a website / marketplace
lead is still received and stored, but nothing processes it: it is parked on a pending timer that
is due at once. #714 made the timer claim and the scheduler's scan skip every timer of a held
workspace (bar the data-rights kinds), so the timer waits while the hold is on and fires on the
first timer dispatch after the hold is released, with the dispatcher's retries and per-item
isolation. Parked timers are tenant rows under RLS and go with the workspace when a declined
sign-up is purged.

- `inbound.parked_message` carries exactly the `ingest` task payload (a storage key, never the
  message): its handler enqueues the ingest task after the timer's transaction commits.
- `inbound.parked_lead` carries the mapped lead values: its handler turns them into an enquiry in
  the timer's transaction through `lead_intake_service.accept_lead` (live duplicate detection,
  `lead.received` event), dated when the lead really arrived.

The webhook and lead-intake services import this module at load; the handlers import those
services inside their bodies.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import JsonValue

from app.clients.queue.base import TaskQueue
from app.core import clock
from app.core.constants import TaskQueueName
from app.core.logging import get_logger
from app.core.order_constants import LeadField
from app.core.platform_ops_constants import (
    PARKED_LEAD_SUBJECT,
    PARKED_MESSAGE_SUBJECT,
    ParkedInboundTimer,
    PlatformHold,
)
from app.core.tenancy import TenantContext
from app.db.after_commit import after_commit
from app.db.session import DbSession
from app.models.outbox import Timer
from app.repositories.identity import TenantRepository
from app.repositories.lead_source import LeadSourceRepository
from app.repositories.reliability import TimerRepository
from app.services.workspace_hold_service import current_hold

if TYPE_CHECKING:  # timer_handlers builds its registry from this module at import
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

TimerHandler = Callable[[TenantContext, "UnitOfWork", "TimerJob"], Awaitable[None]]

log = get_logger("inbound_parking")

MESSAGE_DEDUPE_PREFIX = "inbound.message:"


async def workspace_hold(db: DbSession, tenant_id: uuid.UUID) -> PlatformHold | None:
    """The workspace's current platform hold, or None (also when there is no tenant row)."""
    tenant = await TenantRepository(db).get(tenant_id)
    return current_hold(tenant) if tenant is not None else None


def message_dedupe_key(webhook_event_id: str) -> str:
    return MESSAGE_DEDUPE_PREFIX + hashlib.sha256(webhook_event_id.encode()).hexdigest()[:40]


async def park_message(
    db: DbSession,
    ctx: TenantContext,
    *,
    connection_id: uuid.UUID,
    payload: dict[str, JsonValue],
    webhook_event_id: str,
) -> Timer:
    """Park an inbound message: `payload` is exactly the `ingest` task payload."""
    return await TimerRepository(db).schedule(
        tenant_id=ctx.tenant_id,
        kind=ParkedInboundTimer.MESSAGE.value,
        subject_type=PARKED_MESSAGE_SUBJECT,
        subject_id=connection_id,
        due_at=clock.now(),
        payload=dict(payload),
        dedupe_key=message_dedupe_key(webhook_event_id),
    )


async def park_lead(
    db: DbSession,
    ctx: TenantContext,
    *,
    lead_source_id: uuid.UUID,
    values: Mapping[LeadField, str],
    received_at: datetime,
) -> Timer:
    """Park a lead's mapped values. Never with a dedupe key: a pending timer's payload would be
    overwritten by the next lead (a retried lead is counted as a duplicate on release instead)."""
    return await TimerRepository(db).schedule(
        tenant_id=ctx.tenant_id,
        kind=ParkedInboundTimer.LEAD.value,
        subject_type=PARKED_LEAD_SUBJECT,
        subject_id=lead_source_id,
        due_at=clock.now(),
        payload={
            "lead_source_id": str(lead_source_id),
            "values": {field.value: value for field, value in values.items()},
            "received_at": received_at.astimezone(UTC).isoformat(),
        },
        dedupe_key=None,
    )


def make_parked_message(queue: Callable[[], TaskQueue]) -> TimerHandler:
    async def handle(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        from app.services.webhook_service import INGEST_TASK

        payload: dict[str, JsonValue] = dict(job.payload)

        async def enqueue() -> None:
            await queue().enqueue(INGEST_TASK, ctx, payload, queue=TaskQueueName.INGEST)

        after_commit(uow.timers.db, enqueue)

    return handle


def _values(raw: object) -> dict[LeadField, str]:
    out: dict[LeadField, str] = {}
    if not isinstance(raw, Mapping):
        return out
    for key, value in raw.items():
        try:
            field = LeadField(str(key))
        except ValueError:
            continue
        if isinstance(value, str):
            out[field] = value
    return out


async def handle_parked_lead(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    from app.services.lead_intake_service import accept_lead

    db = uow.timers.db
    source = await LeadSourceRepository(db).get_one(job.subject_id, lock=True)
    if source is None or source.archived_at is not None or not source.enabled:
        log.info("parked_lead_dropped", lead_source_id=str(job.subject_id))
        return
    received = job.payload.get("received_at")
    received_at = datetime.fromisoformat(received) if isinstance(received, str) else None
    status = await accept_lead(
        ctx, db, source, _values(job.payload.get("values")), received_at=received_at
    )
    log.info("parked_lead_processed", lead_source_id=str(source.id), status=status.value)


def register_inbound_parking_timers(
    registry: TimerHandlerRegistry, queue: Callable[[], TaskQueue] | None = None
) -> None:
    if queue is None:
        from app.clients.queue.factory import get_task_queue

        queue = get_task_queue
    registry.register(ParkedInboundTimer.MESSAGE.value, make_parked_message(queue))
    registry.register(ParkedInboundTimer.LEAD.value, handle_parked_lead)
