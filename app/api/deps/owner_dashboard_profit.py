"""#670 owner dashboard profit

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, _payment_parts, get_current_user, get_tenant_context
from app.api.deps.margin import get_margin_service
from app.core.access_policy import FieldClass, SensitiveResource, field_visible
from app.core.tenancy import TenantContext
from app.repositories.dashboard import OwnerProfitRepository
from app.schemas.auth import CurrentUser
from app.services.margin_service import MarginService
from app.services.owner_profit_service import OwnerProfitService


def get_owner_profit_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    margins: MarginService = Depends(get_margin_service),
) -> OwnerProfitService:
    """Profit of the shipments invoiced in the period: the sum of the per-shipment margins."""
    _, lookups, _ = _payment_parts(db, ctx)
    return OwnerProfitService(
        ctx,
        OwnerProfitRepository(db),
        lookups,
        margins,
        amounts_visible=field_visible(
            current.policy, FieldClass.MARGIN, SensitiveResource.SALES_ORDER
        ),
    )
