"""#308 cases

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_numbering_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.case import CaseRepository, CaseSettingsRepository
from app.repositories.reliability import TimerRepository
from app.schemas.auth import CurrentUser
from app.services.case_service import (
    CaseRepositories,
    CaseService,
    CaseSettingsService,
)


async def get_case_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CaseService:
    """Cases: buyer and supplier complaints and requests tracked to resolution."""
    return CaseService(
        ctx,
        CaseRepositories(
            cases=CaseRepository(db),
            settings=CaseSettingsRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        permissions=current.permissions,
    )


def get_case_settings_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CaseSettingsService:
    return CaseSettingsService(
        ctx, CaseSettingsRepository(db), AuditRepository(db), EventRepository(db)
    )
