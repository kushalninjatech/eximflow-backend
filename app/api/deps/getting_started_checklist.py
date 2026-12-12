"""#37 getting started checklist (ONB-08)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.onboarding import GettingStartedRepository
from app.services.onboarding_service import GettingStartedService


def get_getting_started_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> GettingStartedService:
    """Onboarding progress plus the checklist; serves every /onboarding route."""
    return GettingStartedService(
        ctx,
        GettingStartedRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )
