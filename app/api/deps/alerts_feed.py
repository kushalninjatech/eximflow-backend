"""#651 alerts feed

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.schemas.auth import CurrentUser
from app.services.alerts.feed import AlertFeedService


def get_alert_feed_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> AlertFeedService:
    """The alerts feed (ADR 0700): sources registered per kind, states per alert key."""
    return AlertFeedService(ctx, db, current)
