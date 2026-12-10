"""#53 invoice tax treatment and e-invoice reference (ADR 0281)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_receivables_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.services.invoice_tax.service import InvoiceTaxService
from app.services.receivables_service import ReceivablesService


async def get_invoice_tax_service(
    db: AsyncSession = DB,
    receivables: ReceivablesService = Depends(get_receivables_service),
    ctx: TenantContext = Depends(get_tenant_context),
) -> InvoiceTaxService:
    return InvoiceTaxService.on(ctx, db, receivables)
