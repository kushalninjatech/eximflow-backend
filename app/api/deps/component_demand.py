"""#674 component demand

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_purchase_order_service, get_tenant_context
from app.core.access_policy import FieldClass, SensitiveResource, field_visible
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bom import BomRepository
from app.repositories.component_demand import ComponentDemandRepository
from app.schemas.auth import CurrentUser
from app.services.component_demand.service import ComponentDemandService
from app.services.purchase_order_service import PurchaseOrderService


def get_component_demand_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    purchase_orders: PurchaseOrderService = Depends(get_purchase_order_service),
) -> ComponentDemandService:
    """Component demand from BOMs (ADR 0731); POs are created through the purchase order service."""
    # Hidden when suppliers are hidden on purchase orders or on product suppliers (ADR 0145).
    suppliers_visible = field_visible(
        current.policy, FieldClass.SUPPLIER, SensitiveResource.PURCHASE_ORDER
    ) and field_visible(current.policy, FieldClass.SUPPLIER, SensitiveResource.PRODUCT_SUPPLIER)
    return ComponentDemandService(
        ctx,
        ComponentDemandRepository(db),
        BomRepository(db),
        AuditRepository(db),
        EventRepository(db),
        purchase_orders,
        suppliers_visible=suppliers_visible,
    )
