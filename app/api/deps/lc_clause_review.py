"""#200 LC clause review: the service, on the request's transaction."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.lc.clause_review import LcClauseReviewReader
from app.ai.router.router import ModelRouter
from app.api.deps.ai_twins_base import get_ai_suggestion_service
from app.api.deps.base import DB, get_current_user, get_model_router, get_tenant_context
from app.api.deps.import_lc import get_lc_member_service
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository
from app.repositories.lc_clause_review import LcClauseReviewRepository
from app.schemas.auth import CurrentUser
from app.services.ai_suggestion_service import AISuggestionService
from app.services.lc_clause_review_service import LcClauseReviewService
from app.services.letter_of_credit_service import LetterOfCreditService


def get_lc_clause_review_reader(
    router: ModelRouter = Depends(get_model_router),
) -> LcClauseReviewReader:
    return LcClauseReviewReader(router)


def get_lc_clause_review_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    lcs: LetterOfCreditService = Depends(get_lc_member_service),
    reader: LcClauseReviewReader = Depends(get_lc_clause_review_reader),
    suggestions: AISuggestionService = Depends(get_ai_suggestion_service),
    current: CurrentUser = Depends(get_current_user),
) -> LcClauseReviewService:
    return LcClauseReviewService(
        ctx,
        lcs,
        LcClauseReviewRepository(db),
        reader,
        suggestions,
        AuditRepository(db),
        permissions=current.permissions,
    )
