"""#216 shipment costs

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.shipment_costs import ShipmentCostsRepository
from app.schemas.auth import CurrentUser
from app.services.shipment_costs_service import ShipmentCostsService


def get_shipment_costs_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ShipmentCostsService:
    """Costed against actual costs of a shipment; amounts follow the caller's field policy on
    supplier bills (ADR 0371 §5, 0145)."""
    return ShipmentCostsService(ctx.tenant_id, ShipmentCostsRepository(db), current.policy)
