"""#260 commissions payable (ADR 0411): the service that lists, summarises and settles accruals."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_current_user,
    get_outgoing_payment_service,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.commission_accrual import CommissionAccrualRepository
from app.schemas.auth import CurrentUser
from app.services.commission_accrual_service import CommissionAccrualService
from app.services.outgoing_payment_service import OutgoingPaymentService


def get_commission_accrual_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    payments: OutgoingPaymentService = Depends(get_outgoing_payment_service),
) -> CommissionAccrualService:
    """Amounts follow the caller's field policy on sales orders (cost and margin, ADR 0411)."""
    return CommissionAccrualService(
        ctx,
        CommissionAccrualRepository(db),
        AuditRepository(db),
        EventRepository(db),
        policy=current.policy,
        payments=payments,
    )
