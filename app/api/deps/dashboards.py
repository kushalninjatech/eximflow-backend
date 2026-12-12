"""#253 dashboards (saved sets of report widgets)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.dashboard import DashboardDefinitionRepository
from app.repositories.identity import TenantRepository
from app.repositories.view import SavedViewRepository
from app.schemas.auth import CurrentUser
from app.services.dashboard_service import DashboardService


def get_dashboard_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> DashboardService:
    """Saved dashboards; serves every /dashboards route except the owner dashboard."""
    return DashboardService(
        ctx,
        DashboardDefinitionRepository(db),
        SavedViewRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
        policy=current.policy,
    )
