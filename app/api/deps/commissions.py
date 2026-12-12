"""#255 commissions (ADR 0411)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.commission import CommissionAgreementRepository
from app.schemas.auth import CurrentUser
from app.services.commission_agreement_service import (
    CommissionAgreementService,
    CommissionRepositories,
)


def get_commission_agreement_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CommissionAgreementService:
    """Commission agreements (ADR 0411): their terms follow the caller's field policy."""
    return CommissionAgreementService(
        ctx,
        CommissionRepositories(
            agreements=CommissionAgreementRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        policy=current.policy,
    )
