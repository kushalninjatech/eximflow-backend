"""#99 report questions

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.reports.planner import ReportQueryPlanner
from app.ai.router.router import ModelRouter
from app.api.deps.base import (
    DB,
    get_current_user,
    get_model_router,
    get_report_service,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.report_question import ReportQuestionRunRepository
from app.schemas.auth import CurrentUser
from app.services.report_question_service import ReportQuestionService
from app.services.report_service import ReportService


def get_report_question_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    reports: ReportService = Depends(get_report_service),
    router: ModelRouter = Depends(get_model_router),
) -> ReportQuestionService:
    return ReportQuestionService(
        ctx,
        current.user_id,
        reports,
        ReportQuestionRunRepository(db),
        ReportQueryPlanner(router),
    )
