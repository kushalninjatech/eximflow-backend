"""#67 desks overview and next steps

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_ai_feature_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.approval import ApprovalRepository
from app.repositories.desk import DeskRepositories
from app.services.ai_feature_service import AIFeatureService
from app.services.desk_overview_service import DeskOverviewService
from app.services.next_steps_service import NextStepsService


def get_desk_overview_service(
    db: AsyncSession = DB,
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> DeskOverviewService:
    """Desks overview (ADR 0211): flat reads on the request's transaction."""
    return DeskOverviewService(DeskRepositories.on(db), ApprovalRepository(db), features)


def get_next_steps_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> NextStepsService:
    """Next steps on a record: deterministic, no model (ADR 0211)."""
    return NextStepsService(ctx, DeskRepositories.on(db), features)
