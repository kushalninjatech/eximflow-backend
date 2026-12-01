"""Product certificate expiry reminders (ADR 0134): a timer per reminder day raises a task on the
certificate and an event (the activity feed and the live stream read events). Idempotent: the task
carries the timer's dedupe key, so a re-delivered timer adds nothing; a reminder for an archived
certificate, or one whose expiry date changed since it was scheduled, does nothing."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING

from app.core import copy
from app.core.constants import ActorType, AuditAction
from app.core.logging import get_logger
from app.core.quality_constants import CERTIFICATE_SUBJECT
from app.core.shipment_constants import TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.task import Task
from app.repositories.product import ProductRepository
from app.repositories.quality import ProductCertificateRepository
from app.repositories.shipment import TaskRepository

if TYPE_CHECKING:
    from app.repositories.unit_of_work import UnitOfWork
    from app.services.timer_handlers import TimerJob

log = get_logger("product_certificates")


async def handle_certificate_expiry(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    cert = await uow.repo(ProductCertificateRepository).get_live(job.subject_id)
    valid_to = str(job.payload.get("valid_to", ""))
    if cert is None or cert.valid_to is None or cert.valid_to.isoformat() != valid_to:
        log.info("certificate_reminder_stale", timer_id=str(job.id))
        return
    key = job.dedupe_key or (
        f"product_certificate.expiry:{cert.id}:{valid_to}:{job.payload.get('offset')}"
    )
    tasks = uow.repo(TaskRepository)
    if await tasks.get_by_dedupe_key(key) is not None:
        return
    product = await uow.repo(ProductRepository).get(cert.product_id)
    sku = product.sku if product is not None else ""
    days_left = (cert.valid_to - job.due_at.date()).days
    template = "certificate_expired_task" if days_left < 0 else "certificate_expiring_task"
    title = copy.QUALITY[template].format(name=cert.name, sku=sku, date=_date(cert.valid_to))
    task = await tasks.add(
        Task(
            tenant_id=ctx.tenant_id,
            # The task lives on the certificate (its files and notes are there, ADR 0075).
            record_type=SubjectType.PRODUCT_CERTIFICATE.value,
            record_id=cert.id,
            subject_type=CERTIFICATE_SUBJECT,
            subject_id=cert.id,
            title=title[:300],
            detail=copy.QUALITY["certificate_expiring_detail"],
            status=TaskStatus.OPEN.value,
            due_at=datetime.combine(cert.valid_to, time(0), tzinfo=UTC),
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
    await uow.events.append(
        ctx,
        type="product_certificate.expiring" if days_left >= 0 else "product_certificate.expired",
        subject_type=CERTIFICATE_SUBJECT,
        subject_id=cert.id,
        payload={
            "task_id": str(task.id),
            "product_id": str(cert.product_id),
            "certificate_type": cert.certificate_type,
            "number": cert.number,
            "valid_to": cert.valid_to.isoformat(),
            "days_left": days_left,
            "actor": ActorType.SYSTEM.value,
        },
    )


def _date(value: date) -> str:
    return value.strftime("%d %b %Y")
