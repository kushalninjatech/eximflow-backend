"""#199 split merge (ADR 0351)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_numbering_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.shipment import ShipmentRepositories
from app.services.numbering_service import NumberingService
from app.services.shipment_split_service import ShipmentSplitService
from app.services.shipments.coordinator import ShipmentCoordinator


def get_shipment_split_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> ShipmentSplitService:
    """Split and merge go through the coordinator, which numbers the new shipment of a split."""
    repos = ShipmentRepositories.from_session(db)
    return ShipmentSplitService(ctx, repos, ShipmentCoordinator(ctx, repos, numbering))
