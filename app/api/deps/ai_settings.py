"""#34 AI settings

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository
from app.services.ai_settings_service import AISettingsService


def get_ai_settings_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AISettingsService:
    return AISettingsService(
        ctx, AIWorkspaceSettingsRepository(db), AuditRepository(db), EventRepository(db)
    )
