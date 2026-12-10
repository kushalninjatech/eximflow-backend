"""#40 AI runs API (screen AI-13)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user
from app.core.access_policy import FieldClass, SensitiveResource, field_visible
from app.repositories.ai_run import AIRunViewRepository
from app.schemas.auth import CurrentUser
from app.services.ai_run_query_service import AIRunQueryService


def get_ai_run_query_service(
    db: AsyncSession = DB, current: CurrentUser = Depends(get_current_user)
) -> AIRunQueryService:
    """AI activity (screen AI-13): runs and their calls; cost only for members who may see it."""
    return AIRunQueryService(
        AIRunViewRepository(db),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.APPROVAL),
    )
