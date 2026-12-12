"""#264 report schedules (RPT-15, ADR 0393)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_approval_service, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.dashboard import DashboardDefinitionRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.repositories.report_schedule import ReportScheduleRepository
from app.repositories.view import SavedViewRepository
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService
from app.services.report_schedule_service import (
    ReportScheduleApprovalApplier,
    ReportScheduleService,
    ScheduleRepositories,
)


def _report_schedule_applier(db: AsyncSession, ctx: TenantContext) -> ReportScheduleApprovalApplier:
    """Applied by the approving person, in the approval's transaction."""
    return ReportScheduleApprovalApplier(
        ctx,
        ReportScheduleRepository(db),
        AuditRepository(db),
        EventRepository(db),
        timers=TimerRepository(db),
    )


def get_report_schedule_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    approvals: ApprovalService = Depends(get_approval_service),
) -> ReportScheduleService:
    """Report schedules; outside recipients are approved through Approvals."""
    return ReportScheduleService(
        ctx,
        ScheduleRepositories(
            schedules=ReportScheduleRepository(db),
            dashboards=DashboardDefinitionRepository(db),
            saved_views=SavedViewRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
            timers=TimerRepository(db),
        ),
        approvals,
        permissions=current.permissions,
        policy=current.policy,
    )
