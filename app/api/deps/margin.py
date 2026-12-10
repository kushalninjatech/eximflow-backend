"""#223 margin

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.margin import MarginRepository
from app.repositories.payments import PaymentRepositories
from app.repositories.shipment_costs import ShipmentCostsRepository
from app.schemas.auth import CurrentUser
from app.services.margin_service import MarginService
from app.services.realised_fx_service import RealisedFxCalculator
from app.services.shipment_costs_service import ShipmentCostsService


def get_margin_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> MarginService:
    """Profit of a shipment or a sales order; amounts follow the caller's margin and cost
    visibility (ADR 0371 "Profit", 0145)."""
    repos = PaymentRepositories.on(db)
    costs_repo = ShipmentCostsRepository(db)
    return MarginService(
        ctx.tenant_id,
        MarginRepository(db),
        ShipmentCostsService(ctx.tenant_id, costs_repo, current.policy),
        costs_repo,
        RealisedFxCalculator(repos.realised_fx, repos.fx_rates),
        repos.realised_fx,
        current.policy,
    )
