"""#116 export-control checks (ADR 0284)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.export_control_decisions import (
    ExportControlDecisionRepository,
    ExportControlLookups,
)
from app.repositories.export_controls import ExportControlClassificationRepository
from app.repositories.identity import TenantRepository
from app.repositories.payments import FxRateRepository
from app.schemas.auth import CurrentUser
from app.services.export_controls.confirm_guard import ExportControlConfirmGuard
from app.services.export_controls.decision_service import (
    ExportControlDecisionService,
    ExportControlRepositories,
)


def _export_control_checks(
    db: AsyncSession, ctx: TenantContext, permissions: frozenset[Permission] = frozenset()
) -> ExportControlDecisionService:
    return ExportControlDecisionService(
        ctx,
        ExportControlRepositories(
            decisions=ExportControlDecisionRepository(db),
            lookups=ExportControlLookups(db),
            classifications=ExportControlClassificationRepository(db),
            fx_rates=FxRateRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=permissions,
    )


def _export_control_confirm_guard(
    db: AsyncSession, ctx: TenantContext
) -> ExportControlConfirmGuard:
    return ExportControlConfirmGuard(_export_control_checks(db, ctx))


def get_export_control_decision_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExportControlDecisionService:
    """A sales order's export-control decisions and where its lines stand (SO-02i)."""
    return _export_control_checks(db, ctx, current.permissions)
