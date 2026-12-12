"""#179 AI twins base: AI suggestions

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_suggestion import AISuggestionRepository
from app.schemas.auth import CurrentUser
from app.services.ai_suggestion_service import AISuggestionService


def get_ai_suggestion_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> AISuggestionService:
    """AI suggestions (#179): the permissions to read and decide follow each subject type."""
    return AISuggestionService(
        ctx,
        db,
        suggestions=AISuggestionRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        permissions=current.permissions,
    )
