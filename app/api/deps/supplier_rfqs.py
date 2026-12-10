"""#235 supplier rfqs

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_approval_service,
    get_current_user,
    get_numbering_service,
    get_purchase_order_service,
    get_tenant_context,
)
from app.core.access_policy import FieldClass, SensitiveResource, field_visible
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.supplier_rfq import SupplierRfqRepository
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService
from app.services.purchase_order_service import PurchaseOrderService
from app.services.supplier_rfq_service import (
    SupplierRfqRepositories,
    SupplierRfqService,
)


async def get_supplier_rfq_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
    purchase_orders: PurchaseOrderService = Depends(get_purchase_order_service),
    current: CurrentUser = Depends(get_current_user),
) -> SupplierRfqService:
    """Supplier RFQs: sending proposes approvals; awarding can draft a purchase order."""
    return SupplierRfqService(
        ctx,
        SupplierRfqRepositories(
            rfqs=SupplierRfqRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        approvals,
        purchase_orders,
        costs_visible=field_visible(
            current.policy, FieldClass.COST, SensitiveResource.PURCHASE_ORDER
        ),
        suppliers_visible=field_visible(
            current.policy, FieldClass.SUPPLIER, SensitiveResource.PURCHASE_ORDER
        ),
    )
