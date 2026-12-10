"""#146 FTA origin worksheets (ADR 0287)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.origin import OriginWorksheetRepository
from app.rules.origin.loader import AgreementCatalog, production_agreements
from app.schemas.auth import CurrentUser
from app.services.origin_service import (
    OriginRepositories,
    OriginWorksheetService,
)


def get_origin_agreements() -> AgreementCatalog:
    """The trade agreements on offer (tests override this with the synthetic agreement)."""
    return production_agreements()


def get_origin_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    agreements: AgreementCatalog = Depends(get_origin_agreements),
) -> OriginWorksheetService:
    """Origin worksheets: rules of origin per product and trade agreement."""
    return OriginWorksheetService(
        ctx,
        OriginRepositories(
            worksheets=OriginWorksheetRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        agreements,
        permissions=current.permissions,
    )
