"""Registration expiry reminders (ADR 0078): a timer per reminder day raises a task and a
notification event. Idempotent: the task carries the timer's dedupe key, so a re-delivered timer
adds nothing; a reminder for an archived registration, or one whose expiry date changed since it
was scheduled, does nothing."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING

from app.core import copy
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.task import Task
from app.packs.registry import get_pack
from app.repositories.company import CompanyRegistrationRepository
from app.repositories.shipment import TaskRepository

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerJob

log = get_logger("registrations")
SUBJECT = "company_registration"


async def handle_registration_expiry(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    reg = await uow.repo(CompanyRegistrationRepository).get_live(job.subject_id)
    valid_to = str(job.payload.get("valid_to", ""))
    if reg is None or reg.valid_to is None or reg.valid_to.isoformat() != valid_to:
        log.info("registration_reminder_stale", timer_id=str(job.id))
        return
    key = job.dedupe_key or f"registration.expiry:{reg.id}:{valid_to}:{job.payload.get('offset')}"
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    today = job.due_at.date()
    days_left = (reg.valid_to - today).days
    rtype = get_pack(reg.country).registration_type(reg.type_code)
    name = rtype.name if rtype is not None else reg.type_code
    template = "registration_expired_task" if days_left < 0 else "registration_expiring_task"
    title = copy.COMPANY[template].format(name=name, number=reg.number, date=_date(reg.valid_to))
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            # The task lives on the registration (its page and SET-03 show it, ADR 0075).
            record_type=SubjectType.COMPANY_REGISTRATION.value,
            record_id=reg.id,
            subject_type=SUBJECT,
            subject_id=reg.id,
            title=title[:300],
            detail=copy.COMPANY["registration_expiring_detail"],
            status=TaskStatus.OPEN.value,
            due_at=datetime.combine(reg.valid_to, time(0), tzinfo=UTC),
            source=TaskSource.TIMER.value,
            dedupe_key=key,
        )
    )
    await uow.audit.record(
        ctx,
        action=AuditAction.CREATE,
        subject_type="task",
        subject_id=task.id,
        summary=title[:500],
    )
    # The notification: the live stream and the bell read domain events.
    await uow.events.append(
        ctx,
        type="registration.expiring" if days_left >= 0 else "registration.expired",
        subject_type=SUBJECT,
        subject_id=reg.id,
        payload={
            "task_id": str(task.id),
            "type_code": reg.type_code,
            "number": reg.number,
            "valid_to": reg.valid_to.isoformat(),
            "days_left": days_left,
            "actor": ActorType.SYSTEM.value,
        },
    )


def _date(value: date) -> str:
    return value.strftime("%d %b %Y")
