"""#46 compliance calendar (CMP-01)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, _amounts_visible, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.compliance_calendar import ComplianceCalendarRepository
from app.repositories.identity import TenantRepository
from app.schemas.auth import CurrentUser
from app.services.compliance_calendar_service import ComplianceCalendarService


def get_compliance_calendar_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ComplianceCalendarService:
    """Read-only aggregation; claim and proceeds deadlines need `finance:read`."""
    return ComplianceCalendarService(
        ctx,
        ComplianceCalendarRepository(db),
        TenantRepository(db),
        finance_visible=_amounts_visible(current),
    )
