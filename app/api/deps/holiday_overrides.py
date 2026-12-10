"""#35 holiday overrides

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.calendar import HolidayOverrideRepository
from app.services.holiday_override_service import HolidayOverrideService


def get_holiday_override_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> HolidayOverrideService:
    return HolidayOverrideService(
        ctx, HolidayOverrideRepository(db), AuditRepository(db), EventRepository(db)
    )
