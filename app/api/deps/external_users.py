"""#173 external users

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from datetime import timedelta

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.external_user import (
    ExternalAccessGrantRepository,
    ExternalLookups,
    ExternalUserRepository,
)
from app.repositories.reliability import OutboxRepository
from app.schemas.auth import CurrentUser
from app.services.external_user_service import (
    ExternalUserRepositories,
    ExternalUserService,
)


def get_external_user_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExternalUserService:
    """Outside people (ADR 0410): invitations use the workspace invitation lifetime and go out as
    application-level invitations through the outbox (ADR 0450)."""
    settings = get_settings()
    # TODO(#182): pass the portal's sign-in address as `redirect_url` once the portal sign-in
    # ticket gives the portal one; until then Clerk's hosted sign-up is used (ADR 0410 §0).
    return ExternalUserService(
        ctx,
        ExternalUserRepositories(
            users=ExternalUserRepository(db),
            grants=ExternalAccessGrantRepository(db),
            lookups=ExternalLookups(db),
            outbox=OutboxRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
        invitation_ttl=timedelta(days=settings.invitation_expiry_days),
    )
