"""#284 guarantees

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_guarantee import BankGuaranteeRepository
from app.repositories.bank_submission import BankLookupRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.schemas.auth import CurrentUser
from app.services.bank_guarantee_service import (
    BankGuaranteeRepositories,
    BankGuaranteeService,
)


def get_bank_guarantee_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> BankGuaranteeService:
    """Bank guarantees and standby LCs: finance data."""
    return BankGuaranteeService(
        ctx,
        BankGuaranteeRepositories(
            guarantees=BankGuaranteeRepository(db),
            lookups=BankLookupRepository(db),
            tenants=TenantRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )
