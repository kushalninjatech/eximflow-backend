"""#186 inland trips (ADR 0350)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.inland_trip import InlandTripRepository
from app.repositories.shipment import ShipmentRepositories
from app.services.inland_trip_service import InlandTripService
from app.services.shipments.coordinator import ShipmentCoordinator


def get_inland_trip_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> InlandTripService:
    repos = ShipmentRepositories.from_session(db)
    return InlandTripService(
        repos.shipments, InlandTripRepository(db), ShipmentCoordinator(ctx, repos)
    )
