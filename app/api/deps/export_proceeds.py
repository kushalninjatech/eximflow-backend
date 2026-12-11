"""#865 export proceeds countdown per shipping bill (RLS-01): read-only."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.export_proceeds import ExportProceedsRepository
from app.repositories.identity import TenantRepository
from app.services.export_proceeds_service import ExportProceedsService


async def get_export_proceeds_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> ExportProceedsService:
    return ExportProceedsService(ctx, ExportProceedsRepository(db), TenantRepository(db))
