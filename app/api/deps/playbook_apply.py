"""#195 apply a playbook to a shipment (TSK-04)."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_subject_access, get_task_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository
from app.repositories.identity import TenantRepository
from app.repositories.playbook import PlaybookRepository
from app.repositories.records import MemberDirectory, TaskRecordRepository
from app.repositories.shipment import (
    BookingRepository,
    MilestoneRepository,
    ShipmentRepositories,
    ShipmentRepository,
)
from app.services.playbook_apply_service import PlaybookApplyService
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.subject_access import SubjectAccess
from app.services.task_service import TaskService


def get_playbook_apply_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    tasks: TaskService = Depends(get_task_service),
) -> PlaybookApplyService:
    return PlaybookApplyService(
        ctx,
        access,
        PlaybookRepository(db),
        ShipmentRepository(db),
        BookingRepository(db),
        MilestoneRepository(db),
        TenantRepository(db),
        MemberDirectory(db),
        TaskRecordRepository(db),
        ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db)),
        tasks,
        AuditRepository(db),
    )
