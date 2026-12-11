"""#884 the bank's own view of an export shipping bill (RLS-01)."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.export_proceeds import ExportProceedsRepository
from app.repositories.identity import TenantRepository
from app.repositories.proceeds_bank_confirmation import ProceedsBankConfirmationRepository
from app.services.proceeds_bank_confirmation_service import ProceedsBankConfirmationService


def get_proceeds_bank_confirmation_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> ProceedsBankConfirmationService:
    return ProceedsBankConfirmationService(
        ctx,
        ProceedsBankConfirmationRepository(db),
        ExportProceedsRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )
