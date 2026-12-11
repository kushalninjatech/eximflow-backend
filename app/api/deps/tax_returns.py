"""#864 IGST refund pre-check: tax returns read back and checked against the refund claims."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_incentive_service, get_shipping_bills, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.tax_return import TaxReturnLineRepository, TaxReturnRepository
from app.services.incentive_service import IncentiveService
from app.services.payments.shipping_bills import ShippingBillDirectory
from app.services.tax_returns.service import TaxReturnService


def get_tax_return_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    bills: ShippingBillDirectory = Depends(get_shipping_bills),
    claims: IncentiveService = Depends(get_incentive_service),  # --- #881 pre-check blockers
) -> TaxReturnService:
    """Tax returns uploaded per period and the refund pre-check against them (#864)."""
    return TaxReturnService(
        ctx,
        TaxReturnRepository(db),
        TaxReturnLineRepository(db),
        LegalEntityRepository(db),
        bills,
        AuditRepository(db),
        EventRepository(db),
        claims=claims,  # --- #881 pre-check blockers
    )
