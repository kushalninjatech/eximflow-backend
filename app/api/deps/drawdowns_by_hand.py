"""#510 drawdowns by hand (ADR 0455 §5)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.api.deps.export_control_api import get_export_licence_service
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.export_control_decisions import ExportControlLookups
from app.repositories.export_controls import (
    ExportLicenceDrawdownRepository,
    ExportLicenceRepository,
)
from app.schemas.auth import CurrentUser
from app.services.export_controls.manual_drawdowns import (
    ManualDrawdownRepositories,
    ManualDrawdownService,
)


def get_manual_drawdown_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ManualDrawdownService:
    """Give an export licence drawdown back, or record one by hand (ECL-02)."""
    return ManualDrawdownService(
        ctx,
        ManualDrawdownRepositories(
            licences=ExportLicenceRepository(db),
            drawdowns=ExportLicenceDrawdownRepository(db),
            lookups=ExportControlLookups(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        get_export_licence_service(db, ctx, current),
        permissions=current.permissions,
    )
