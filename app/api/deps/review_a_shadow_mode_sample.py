"""#50 Review a shadow-mode sample

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_ai_feature_service, get_current_user, get_tenant_context
from app.core.access_policy import cost_documents_visible
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.shadow import ShadowRepositories
from app.schemas.auth import CurrentUser
from app.services.ai_feature_service import AIFeatureService
from app.services.shadow.accuracy import AccuracyService


def get_accuracy_review_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    features: AIFeatureService = Depends(get_ai_feature_service),
    current: CurrentUser = Depends(get_current_user),
) -> AccuracyService:
    """The accuracy service with the audit log, for the route that writes (BM-203)."""
    return AccuracyService(
        ctx,
        ShadowRepositories.for_session(db),
        features,
        cost_documents=(
            None if cost_documents_visible(current.policy) else CostDocumentRepository(db)
        ),
        audit=AuditRepository(db),
    )
