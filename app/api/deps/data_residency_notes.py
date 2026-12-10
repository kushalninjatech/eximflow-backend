"""#74 data-residency notes

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository
from app.services.residency_service import ResidencyService


def get_residency_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> ResidencyService:
    return ResidencyService(ctx, TenantRepository(db), LegalEntityRepository(db))
