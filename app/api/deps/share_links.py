"""#214 share links

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.share_link import ShareLinkRepository
from app.schemas.auth import CurrentUser
from app.services.share_link_service import ShareLinkService


def get_share_link_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ShareLinkService:
    """Share links (ADR 0391): the workspace side; the public page is #222."""
    return ShareLinkService(
        ctx,
        ShareLinkRepository(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
        policy=current.policy,
        web_app_url=get_settings().web_app_url,
    )
