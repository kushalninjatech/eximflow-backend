"""#252 insurance declarations (ADR 0354)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_numbering_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.insurance_declaration import (
    InsuranceDeclarationRepository,
)
from app.services.insurance_declaration_service import (
    DeclarationRepositories,
    InsuranceDeclarationService,
)
from app.services.numbering_service import NumberingService


def get_insurance_declaration_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> InsuranceDeclarationService:
    """Insurance declarations (ADR 0354): finance data, so `finance:read` / `finance:write`."""
    return InsuranceDeclarationService(
        ctx,
        DeclarationRepositories(
            declarations=InsuranceDeclarationRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        numbering,
    )
