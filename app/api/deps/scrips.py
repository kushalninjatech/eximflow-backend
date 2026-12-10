"""#315 scrips (ADR 0377)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.repositories.scrip import ScripRepository
from app.services.scrip_service import ScripRepositories, ScripService


def get_scrip_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> ScripService:
    """Duty-credit scrips (ADR 0377): finance data, recorded only."""
    return ScripService(
        ctx,
        ScripRepositories(
            scrips=ScripRepository(db),
            tenants=TenantRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
    )
