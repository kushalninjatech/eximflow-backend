"""#86 supplier pre-alerts on import shipments."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.document import DocumentTypeRepository
from app.repositories.import_side import ShipmentPreAlertRepository
from app.repositories.shipment import ShipmentRepositories
from app.services.import_side.pre_alerts import PreAlertService
from app.services.shipments.coordinator import ShipmentCoordinator


def get_pre_alert_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> PreAlertService:
    repos = ShipmentRepositories.from_session(db)
    return PreAlertService(
        ctx,
        repos,
        ShipmentPreAlertRepository(db),
        DocumentTypeRepository(db),
        ShipmentCoordinator(ctx, repos),
    )
