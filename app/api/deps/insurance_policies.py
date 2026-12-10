"""#239 insurance policies (ADR 0354)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.insurance import InsurancePolicyRepository
from app.schemas.auth import CurrentUser
from app.services.insurance_policy_service import (
    InsurancePolicyService,
    InsuranceRepositories,
)


def get_insurance_policy_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> InsurancePolicyService:
    """Insurance policies (ADR 0354): finance data, so `finance:read` / `finance:write`."""
    return InsurancePolicyService(
        ctx,
        InsuranceRepositories(
            policies=InsurancePolicyRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )
