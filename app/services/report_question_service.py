"""Questions answered as reports (ADR 0456, #99): `POST /reports/ask`.

The service asks the planner for a report query, writes one `report_question_runs` row in the
request's session and returns the query. It never reads report data. A model failure is a 200
with `status: "failed"` so the row survives and the screen shows the manual way. The log is an AI
usage log like `ai_runs`: no audit row, no event.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.ai.reports.planner import CheckedQuery, ReportQueryPlanner
from app.core.ai_assist_constants import ReportQuestionStatus
from app.core.tenancy import TenantContext
from app.models.report_question_run import ReportQuestionRun
from app.repositories.report_question import ReportQuestionRunRepository
from app.schemas.report_question import (
    ReportAskAlternative,
    ReportAskCreate,
    ReportAskDropped,
    ReportAskQuery,
    ReportAskRead,
)
from app.services.report_service import ReportService


def _query_json(checked: CheckedQuery) -> dict[str, object]:
    return {"filters": checked.filters, "group_by": checked.group_by, "sort": checked.sort}


class ReportQuestionService:
    def __init__(
        self,
        ctx: TenantContext,
        user_id: uuid.UUID | None,
        reports: ReportService,
        runs: ReportQuestionRunRepository,
        planner: ReportQueryPlanner,
    ) -> None:
        self._ctx = ctx
        self._user_id = user_id
        self._reports = reports
        self._runs = runs
        self._planner = planner

    async def ask(self, body: ReportAskCreate) -> ReportAskRead:
        context = await self._reports.question_context()
        outcome = await self._planner.plan(
            self._ctx,
            body.question,
            reports=context.reports,
            today=context.today,
            time_zone=context.time_zone,
            base_currency=context.base_currency,
            fiscal_year_start_month=context.fiscal_year_start_month,
        )
        checked = outcome.checked
        failed = checked.status is ReportQuestionStatus.FAILED
        run = await self._runs.add(
            ReportQuestionRun(
                tenant_id=self._ctx.tenant_id,
                user_id=self._user_id,
                question=body.question,
                report_key=checked.report_key.value if checked.report_key else None,
                query=_query_json(checked),
                explanation=checked.explanation,
                confidence=None if failed else Decimal(str(checked.confidence)),
                ai_run_id=outcome.ai_run_id,
                status=checked.status.value,
            )
        )
        return ReportAskRead(
            id=run.id,
            question=body.question,
            status=checked.status,
            report_key=checked.report_key,
            title=checked.title,
            query=ReportAskQuery.model_validate(_query_json(checked)),
            explanation=checked.explanation,
            confidence=checked.confidence,
            alternatives=[
                ReportAskAlternative(
                    report_key=a.report_key, title=a.title, explanation=a.explanation
                )
                for a in checked.alternatives
            ],
            dropped=[ReportAskDropped(key=d.key, reason=d.reason) for d in checked.dropped],
        )
