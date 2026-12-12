"""#236 fx contracts (ADR 0373)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_numbering_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.fx_contract import FxContractRepository
from app.repositories.reliability import TimerRepository
from app.schemas.auth import CurrentUser
from app.services.fx_contract_service import (
    FxContractRepositories,
    FxContractService,
)


async def get_fx_contract_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> FxContractService:
    """Forward contracts (ADR 0373): finance data, recorded only."""
    return FxContractService(
        ctx,
        FxContractRepositories(
            contracts=FxContractRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        permissions=current.permissions,
    )
