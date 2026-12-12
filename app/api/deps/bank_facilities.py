"""#241 bank facilities

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_facility import BankFacilityRepository
from app.repositories.bank_submission import BankLookupRepository, BankSubmissionRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.schemas.auth import CurrentUser
from app.services.bank_facility_service import (
    BankFacilityRepositories,
    BankFacilityService,
)


def get_bank_facility_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> BankFacilityService:
    """Trade-finance facilities and their drawdowns: finance data."""
    return BankFacilityService(
        ctx,
        BankFacilityRepositories(
            facilities=BankFacilityRepository(db),
            lookups=BankLookupRepository(db),
            submissions=BankSubmissionRepository(db),
            tenants=TenantRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )
