"""#661 money at risk (ADR 0701); #671 AI layer (the model router, Approvals for drafts)."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.router.router import ModelRouter
from app.api.deps.base import (
    DB,
    get_approval_service,
    get_current_user,
    get_model_router,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.payments import PaymentRepositories
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService
from app.services.money_at_risk import MoneyAtRiskService
from app.services.money_at_risk.ai import MoneyAtRiskModelCalls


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


# --- #671 AI layer: the refresh ranks through the model router; a draft waits in Approvals.
def get_money_at_risk_refresh_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    router: ModelRouter = Depends(get_model_router),
) -> MoneyAtRiskService:
    """The snapshot ranks the open items once (nothing is called while AI is off)."""
    return MoneyAtRiskService(
        ctx,
        db,
        PaymentRepositories.on(db),
        permissions=current.permissions,
        policy=current.policy,
        user_id=current.user_id,
        ai=MoneyAtRiskModelCalls(router),
    )


def get_money_at_risk_draft_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    router: ModelRouter = Depends(get_model_router),
    approvals: ApprovalService = Depends(get_approval_service),
) -> MoneyAtRiskService:
    """Money at risk with Approvals: a drafted next step waits there for a person."""
    return MoneyAtRiskService(
        ctx,
        db,
        PaymentRepositories.on(db),
        permissions=current.permissions,
        policy=current.policy,
        user_id=current.user_id,
        ai=MoneyAtRiskModelCalls(router),
        approvals=approvals,
    )
