"""#294 returns (ADR 0413)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_current_user,
    get_invoice_lifecycle_service,
    get_numbering_service,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.shipment import ShipmentRepositories
from app.repositories.trade_return import TradeReturnRepository
from app.schemas.auth import CurrentUser
from app.services.invoice_lifecycle_service import InvoiceLifecycleService
from app.services.return_service import ReturnRepositories, ReturnService
from app.services.shipments.coordinator import ShipmentCoordinator


async def get_return_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    credit_notes: InvoiceLifecycleService = Depends(get_invoice_lifecycle_service),
) -> ReturnService:
    """Returns: agreeing a credit-note return books its credit note through the invoice-note flow
    (ADR 0102); the re-import shipment is created by the shipment coordinator (ADR 0002)."""
    numbering = await get_numbering_service(db, ctx)
    return ReturnService(
        ctx,
        ReturnRepositories(
            returns=TradeReturnRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        numbering,
        credit_notes,
        ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db), numbering),
        permissions=frozenset(current.permissions),
    )
