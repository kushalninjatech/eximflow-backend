"""Timer handlers of the record framework (ADR 0022 registry): task reminders, the daily
notification digest and export expiry. Each is idempotent: a stale or repeated timer does
nothing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.clients.storage.factory import get_storage
from app.core.permissions import Permission
from app.core.record_constants import RecordTimer
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository
from app.repositories.export import ExportRepository
from app.repositories.identity import TenantRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.records import MemberDirectory, TaskRecordRepository
from app.repositories.reliability import OutboxRepository
from app.repositories.subjects import SubjectRepository
from app.repositories.unit_of_work import UnitOfWork
from app.services.export_service import expire_export
from app.services.notification_service import NotificationService
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.subject_access import SubjectAccess
from app.services.task_service import TaskService

if TYPE_CHECKING:
    from app.services.timer_handlers import TimerHandlerRegistry, TimerJob


async def handle_task_reminder(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    service = TaskService(
        ctx,
        SubjectAccess(frozenset(Permission), uow.repo(SubjectRepository)),
        uow.repo(TaskRecordRepository),
        uow.repo(MemberDirectory),
        ShipmentCoordinator(ctx, uow.shipments),
        uow.audit,
        uow.events,
        uow.timers,
    )
    await service.reminder_due(job.subject_id, due_at=job.due_at)


async def handle_digest(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    hour = job.payload.get("digest_hour")
    service = NotificationService(
        ctx,
        job.subject_id,
        uow.repo(NotificationRepository),
        uow.repo(NotificationPreferenceRepository),
        uow.repo(MemberDirectory),
        uow.repo(TenantRepository),
        uow.timers,
        uow.repo(OutboxRepository),
        uow.repo(AuditRepository),
    )
    await service.send_digest(
        job.subject_id, due_at=job.due_at, digest_hour=hour if isinstance(hour, int) else None
    )


async def handle_export_expire(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
    """Delete the file, keep the row as history. Deleting twice is harmless, so a retry after a
    failed commit is safe."""
    await expire_export(ctx, uow.repo(ExportRepository), get_storage(), job.subject_id)


def register_record_timers(registry: TimerHandlerRegistry) -> None:
    registry.register(RecordTimer.TASK_REMINDER.value, handle_task_reminder)
    registry.register(RecordTimer.NOTIFICATION_DIGEST.value, handle_digest)
    registry.register(RecordTimer.EXPORT_EXPIRE.value, handle_export_expire)
