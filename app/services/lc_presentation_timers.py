"""The reminder before the bank's waiver deadline (#350, ADR 0397 §9): one business day before the
date the bank stated, if the presentation is still undecided, a task on the LC for the LC's
creator, `task.created` (so the `task_assigned` notification rule fires) and
`lc_presentation_received.decision_due`. Idempotent: the task carries the timer's dedupe key; a
decided, cancelled or re-dated presentation makes the timer a no-op."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from app.core import copy
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.rules_constants import LC_PRESENTATION_DECISION_TIMER, LCPresentationReceivedStatus
from app.core.shipment_constants import TaskAssigneeType, TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.task import Task
from app.repositories.lc_presentation_received import LCPresentationReceivedRepository
from app.repositories.shipment import TaskRepository
from app.services.lc_presentation_received_service import (
    SUBJECT,
    UNDECIDED,
    at_nine,
    task_key,
    timer_key,
)

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob

log = get_logger("lc_presentations")
LC_SUBJECT: Final = SubjectType.LETTER_OF_CREDIT.value
_TASK_FIELDS: Final = ("title", "detail", "assignee_user_id", "status", "due_at")


async def handle_decision_due(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    repo = uow.repo(LCPresentationReceivedRepository)
    p = await repo.get(job.subject_id)
    due = str(job.payload.get("decision_due_on", ""))
    if (
        p is None
        or LCPresentationReceivedStatus(p.status) not in UNDECIDED
        or p.decision_due_on is None
        or p.decision_due_on.isoformat() != due
    ):
        log.info("lc_presentation_decision_stale", timer_id=str(job.id))
        return
    key = task_key(job.dedupe_key or timer_key(p.id), p.decision_due_on)
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    lc = await repo.lc(p.letter_of_credit_id)
    if lc is None:  # pragma: no cover - RESTRICT keeps the LC
        return
    zone, _ = await repo.locale(ctx.tenant_id)
    c = copy.LC_PRESENTATIONS_RECEIVED
    number = lc.lc_number or copy.LC_LIFECYCLE["no_number"]
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            record_type=LC_SUBJECT,
            record_id=lc.id,
            subject_type=LC_SUBJECT,
            subject_id=lc.id,
            title=c["decision_task"].format(reference=p.reference, lc=number, date=due)[:300],
            detail=c["decision_detail"],
            assignee_type=TaskAssigneeType.HUMAN.value,
            assignee_user_id=lc.created_by,
            status=TaskStatus.OPEN.value,
            due_at=at_nine(p.decision_due_on, zone),
            source=TaskSource.TIMER.value,
            dedupe_key=key,
        )
    )
    await uow.audit.record(
        ctx,
        action=AuditAction.CREATE,
        subject_type=SubjectType.TASK.value,
        subject_id=task.id,
        summary=task.title[:500],
    )
    await uow.events.append(
        ctx,
        type="task.created",
        subject_type=SubjectType.TASK.value,
        subject_id=task.id,
        payload={
            "task_id": str(task.id),
            "title": task.title,
            "status": task.status,
            "assignee_user_id": str(task.assignee_user_id) if task.assignee_user_id else None,
            "record_type": task.record_type,
            "record_id": str(task.record_id),
            "fields": sorted(_TASK_FIELDS),
            "actor": ActorType.SYSTEM.value,
        },
    )
    await uow.events.append(
        ctx,
        type=f"{SUBJECT}.decision_due",
        subject_type=SUBJECT,
        subject_id=p.id,
        payload={
            "reference": p.reference,
            "letter_of_credit_id": str(lc.id),
            "status": p.status,
            "decision_due_on": due,
            "task_id": str(task.id),
            "actor": ActorType.SYSTEM.value,
        },
    )


def register_lc_presentation_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(LC_PRESENTATION_DECISION_TIMER, handle_decision_due)
