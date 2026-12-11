"""#876 the bank's answer to a bank-charge dispute on a receipt."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_charge_dispute import BankChargeDisputeRepository
from app.repositories.payments import PaymentRepository
from app.schemas.auth import CurrentUser
from app.services.bank_charge_dispute_service import BankChargeDisputeService


def get_bank_charge_dispute_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> BankChargeDisputeService:
    return BankChargeDisputeService(
        ctx,
        permissions=current.permissions,
        disputes=BankChargeDisputeRepository(db),
        payments=PaymentRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
    )
