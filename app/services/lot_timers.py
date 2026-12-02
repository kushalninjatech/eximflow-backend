"""Lot expiry alerts (ADR 0140 §6): a timer per alert day raises a task on the lot and an event
(the bell and the live stream read events). Idempotent: the task carries the timer's dedupe key,
so a re-delivered timer adds nothing. A stale timer does nothing: the lot was reversed or emptied,
or its expiry date changed since the timer was scheduled. No AI and nothing leaves the company."""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import TYPE_CHECKING

from app.core import clock, copy
from app.core.buying_constants import LOT_EXPIRY_TIMER, LotStatus
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.task import Task
from app.repositories.buying import BuyingLookupRepository, LotRepository
from app.repositories.shipment import TaskRepository
from app.services.buying.support import fmt

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("lots")
LOT = SubjectType.LOT.value


async def handle_lot_expiry(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    lot = await uow.repo(LotRepository).get_one(job.subject_id)
    expected = str(job.payload.get("expires_on", ""))
    if (
        lot is None
        or lot.status == LotStatus.REVERSED.value
        or lot.expires_on is None
        or lot.expires_on.isoformat() != expected
        or lot.on_hand_qty <= 0
    ):
        log.info("lot_expiry_stale", timer_id=str(job.id))
        return
    key = job.dedupe_key or f"{LOT_EXPIRY_TIMER}:{lot.id}:{expected}:{job.payload.get('offset')}"
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    days_left = (lot.expires_on - clock.now().date()).days
    products = await uow.repo(BuyingLookupRepository).products([lot.product_id])
    product = products[lot.product_id].name if lot.product_id in products else lot.ref
    template = "expired_task" if days_left < 0 else "expiring_task"
    title = copy.BUYING[template].format(
        ref=lot.ref, product=product, date=lot.expires_on.strftime("%d %b %Y")
    )
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            # The task lives on the lot (its page shows it, ADR 0075).
            record_type=LOT,
            record_id=lot.id,
            subject_type=LOT,
            subject_id=lot.id,
            title=title[:300],
            detail=copy.BUYING["expiry_detail"].format(
                quantity=fmt(lot.on_hand_qty), unit=lot.unit
            ),
            status=TaskStatus.OPEN.value,
            due_at=datetime.combine(lot.expires_on, time(0), tzinfo=UTC),
            source=TaskSource.TIMER.value,
            dedupe_key=key,
        )
    )
    await uow.audit.record(
        ctx, action=AuditAction.CREATE, subject_type="task", subject_id=task.id, summary=title[:500]
    )
    await uow.events.append(
        ctx,
        type="lot.expired" if days_left < 0 else "lot.expiring",
        subject_type=LOT,
        subject_id=lot.id,
        payload={
            "task_id": str(task.id),
            "ref": lot.ref,
            "expires_on": lot.expires_on.isoformat(),
            "days_left": days_left,
            "actor": ActorType.SYSTEM.value,
        },
    )


def register_lot_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(LOT_EXPIRY_TIMER, handle_lot_expiry)
