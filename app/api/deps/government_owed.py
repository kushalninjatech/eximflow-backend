"""#866 owed by the government."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.government_owed import GovernmentOwedRepository
from app.repositories.identity import TenantRepository
from app.services.money_at_risk.government import GovernmentOwedService


def get_government_owed_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> GovernmentOwedService:
    """Owed by the government: the member's money-at-risk lines of programmes and scrips."""
    return GovernmentOwedService(ctx, GovernmentOwedRepository(db), TenantRepository(db))
