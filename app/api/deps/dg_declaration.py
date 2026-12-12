"""#220 dg declaration (ADR 0352)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_compose_repositories, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.compose import ComposeRepositories
from app.repositories.dg_declaration import DgDeclarationRepository
from app.services.dg_declaration_service import DgDeclarationService


def get_dg_declaration_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
) -> DgDeclarationService:
    """The shipment's DG declaration; its lines read the products' DG data fresh."""
    return DgDeclarationService(ctx, DgDeclarationRepository(db), repos)
