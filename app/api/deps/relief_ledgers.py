"""#297 relief ledgers (ADR 0376)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, _amounts_visible, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.relief import ReliefRepository
from app.schemas.auth import CurrentUser
from app.services.licence_service import LicenceRepositories, LicenceService
from app.services.relief_ledger import AuthorisationLedger


def get_relief_ledger(db: AsyncSession, ctx: TenantContext) -> AuthorisationLedger:
    """The duty-relief ledger on the request's session: claim links move with their claim."""
    return AuthorisationLedger(ctx, ReliefRepository(db), AuditRepository(db), EventRepository(db))


def get_licence_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> LicenceService:
    """Duty-relief licences (ADR 0376): values need `finance:read`."""
    return LicenceService(
        ctx,
        LicenceRepositories(
            relief=ReliefRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        get_relief_ledger(db, ctx),
        amounts_visible=_amounts_visible(current),
    )
