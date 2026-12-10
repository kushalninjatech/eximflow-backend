"""#57 e-invoicing scopes

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.e_invoicing import EntityEInvoiceScopeRepository
from app.repositories.entity import LegalEntityRepository
from app.services.e_invoicing_service import EInvoicingService


def get_e_invoicing_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> EInvoicingService:
    return EInvoicingService(
        ctx,
        entities=LegalEntityRepository(db),
        scopes=EntityEInvoiceScopeRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
    )
