"""#302 buyer variants (ADR 0358)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.compose import DocumentTemplateRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import PartyRepository
from app.repositories.template_buyer_variant import (
    TemplateBuyerVariantRepository,
)
from app.schemas.auth import CurrentUser
from app.services.template_buyer_variant_service import (
    TemplateBuyerVariantService,
)


def get_template_buyer_variant_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> TemplateBuyerVariantService:
    return TemplateBuyerVariantService(
        ctx,
        TemplateBuyerVariantRepository(db),
        PartyRepository(db),
        DocumentTemplateRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )
