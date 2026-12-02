"""The feedback reminder of a dispatched sample (ADR 0137): on its due date, if the buyer's
feedback isn't recorded yet, a task on the sample for whoever requested it and a
`sample.feedback_overdue` event. Idempotent: the task carries the timer's dedupe key; a sample
with feedback, cancelled, archived or given another due date makes the timer a no-op."""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import TYPE_CHECKING

from app.core import copy
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.sell_constants import SAMPLE_FEEDBACK_TIMER, SAMPLE_SUBJECT, SampleStatus
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.tenancy import TenantContext
from app.models.task import Task
from app.repositories.orders import OrderLookupRepository
from app.repositories.samples import SampleRepository
from app.repositories.shipment import TaskRepository

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("samples")


async def handle_feedback_due(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    sample = await uow.repo(SampleRepository).get(job.subject_id)
    due = str(job.payload.get("feedback_due_on", ""))
    if (
        sample is None
        or sample.archived_at is not None
        or sample.status != SampleStatus.DISPATCHED.value
        or sample.feedback_due_on is None
        or sample.feedback_due_on.isoformat() != due
    ):
        log.info("sample_feedback_stale", timer_id=str(job.id))
        return
    key = job.dedupe_key or f"{SAMPLE_FEEDBACK_TIMER}:{sample.id}:{due}"
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    party = (await uow.repo(OrderLookupRepository).parties([sample.customer_id])).get(
        sample.customer_id
    )
    title = copy.SAMPLES["feedback_task"].format(
        customer=party.name if party else copy.SUBJECT_LABELS["party"].lower(), ref=sample.ref
    )
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            record_type=SAMPLE_SUBJECT,
            record_id=sample.id,
            subject_type=SAMPLE_SUBJECT,
            subject_id=sample.id,
            title=title[:300],
            detail=copy.SAMPLES["feedback_detail"].format(
                ref=sample.ref,
                dispatched=sample.dispatched_on.isoformat() if sample.dispatched_on else "-",
            ),
            status=TaskStatus.OPEN.value,
            assignee_user_id=sample.created_by,
            due_at=datetime.combine(sample.feedback_due_on, time(0), tzinfo=UTC),
            source=TaskSource.TIMER.value,
            dedupe_key=key,
        )
    )
    await uow.audit.record(
        ctx, action=AuditAction.CREATE, subject_type="task", subject_id=task.id, summary=title
    )
    await uow.events.append(
        ctx,
        type="sample.feedback_overdue",
        subject_type=SAMPLE_SUBJECT,
        subject_id=sample.id,
        payload={
            "task_id": str(task.id),
            "ref": sample.ref,
            "feedback_due_on": due,
            "actor": ActorType.SYSTEM.value,
        },
    )


def register_sample_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(SAMPLE_FEEDBACK_TIMER, handle_feedback_due)
