"""#661 money at risk (ADR 0701)."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.payments import PaymentRepositories
from app.schemas.auth import CurrentUser
from app.services.money_at_risk import MoneyAtRiskService


def get_money_at_risk_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> MoneyAtRiskService:
    """Money at risk: the member's view of the alert rules that carry money, with rates."""
    return MoneyAtRiskService(
        ctx,
        db,
        PaymentRepositories.on(db),
        permissions=current.permissions,
        policy=current.policy,
        user_id=current.user_id,
    )
