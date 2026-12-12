"""#107 AI highlights on a report

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends

from app.ai.reports.summary import ReportSummariser
from app.ai.router.router import ModelRouter
from app.api.deps.base import get_model_router, get_report_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.services.report_service import ReportService
from app.services.report_summary_service import ReportSummaryService


def get_report_summary_service(
    ctx: TenantContext = Depends(get_tenant_context),
    reports: ReportService = Depends(get_report_service),
    router: ModelRouter = Depends(get_model_router),
) -> ReportSummaryService:
    return ReportSummaryService(ctx, reports, ReportSummariser(router))
