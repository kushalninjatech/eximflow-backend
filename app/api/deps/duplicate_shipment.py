"""#210 duplicate shipment

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_numbering_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.shipment import ShipmentRepositories
from app.services.numbering_service import NumberingService
from app.services.shipment_duplicate_service import ShipmentDuplicateService
from app.services.shipments.coordinator import ShipmentCoordinator


def get_shipment_duplicate_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> ShipmentDuplicateService:
    repos = ShipmentRepositories.from_session(db)
    return ShipmentDuplicateService(ctx, repos, ShipmentCoordinator(ctx, repos, numbering))
