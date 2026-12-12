"""#644 bill of materials

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bom import BomRepository
from app.repositories.product import ProductRepository
from app.services.bom_service import BomService


def get_bom_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> BomService:
    """Bills of materials on products (ADR 0730)."""
    return BomService(
        ctx, BomRepository(db), ProductRepository(db), AuditRepository(db), EventRepository(db)
    )
