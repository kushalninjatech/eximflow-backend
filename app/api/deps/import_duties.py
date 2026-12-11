"""#93 duty and tax on an import declaration: the service that computes and stores it."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.customs import (
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
    CustomsLookupRepository,
)
from app.repositories.import_duties import DutyComputeRepository
from app.services.import_side.duty_service import DutyService


def get_duty_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> DutyService:
    return DutyService(
        ctx,
        CustomsDeclarationRepository(db),
        CustomsDeclarationLineRepository(db),
        DutyComputeRepository(db),
        CustomsLookupRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )
