"""#672 bank charge tariffs per company bank account."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_charge_tariff import BankChargeTariffRepository
from app.schemas.auth import CurrentUser
from app.services.bank_charge_tariff_service import BankChargeTariffService


def get_bank_charge_tariff_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> BankChargeTariffService:
    return BankChargeTariffService(
        ctx,
        tariffs=BankChargeTariffRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        permissions=current.permissions,
    )
