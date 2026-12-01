"""The maturity of an accepted bill (ADR 0100 §5): on the maturity date, if the bill isn't settled,
a task on the bill and a `bank_submission.matured` event. Idempotent: the task carries the timer's
dedupe key; a bill settled, refused or re-accepted with another maturity makes the timer a no-op."""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import TYPE_CHECKING

from app.core import copy
from app.core.bank_constants import BANK_MATURITY_TIMER, BankSubmissionStatus
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.task import Task
from app.repositories.bank_submission import BankSubmissionRepository
from app.repositories.shipment import TaskRepository

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("bank_submissions")
SUBJECT = SubjectType.BANK_SUBMISSION.value


async def handle_maturity(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    sub = await uow.repo(BankSubmissionRepository).get(job.subject_id)
    maturity = str(job.payload.get("maturity_date", ""))
    if (
        sub is None
        or sub.status != BankSubmissionStatus.ACCEPTED.value
        or sub.maturity_date is None
        or sub.maturity_date.isoformat() != maturity
    ):
        log.info("bank_maturity_stale", timer_id=str(job.id))
        return
    key = job.dedupe_key or f"{BANK_MATURITY_TIMER}:{sub.id}:{maturity}"
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    title = copy.BANK_SUBMISSIONS["maturity_task"].format(ref=sub.ref)
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            record_type=SUBJECT,
            record_id=sub.id,
            subject_type=SUBJECT,
            subject_id=sub.id,
            title=title[:300],
            detail=copy.BANK_SUBMISSIONS["maturity_detail"],
            status=TaskStatus.OPEN.value,
            assignee_user_id=sub.created_by,
            due_at=datetime.combine(sub.maturity_date, time(0), tzinfo=UTC),
            source=TaskSource.TIMER.value,
            dedupe_key=key,
        )
    )
    await uow.audit.record(
        ctx, action=AuditAction.CREATE, subject_type="task", subject_id=task.id, summary=title
    )
    await uow.events.append(
        ctx,
        type="bank_submission.matured",
        subject_type=SUBJECT,
        subject_id=sub.id,
        payload={
            "task_id": str(task.id),
            "ref": sub.ref,
            "maturity_date": maturity,
            "amount": str(sub.amount),
            "currency": sub.currency,
            "actor": ActorType.SYSTEM.value,
        },
    )


def register_bank_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(BANK_MATURITY_TIMER, handle_maturity)
