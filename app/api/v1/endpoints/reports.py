"""Reports (RPT-01…RPT-09, ADR 0109): the catalogue and a report's data. Export a report with
`POST /exports {report, filters, group_by, sort, format}`; save a view with
`POST /saved-views {page: "report:<key>", filters, group_by}`."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query, Response

from app.api.deps import get_current_user, get_report_service
from app.api.screens import screens
from app.core.pagination import MAX_LIMIT
from app.schemas.report import ReportCatalogue, ReportData
from app.services.report_service import ReportService

router = APIRouter(prefix="/reports", tags=["reports"], dependencies=[Depends(get_current_user)])

Service = Annotated[ReportService, Depends(get_report_service)]


@router.get(
    "",
    response_model=ReportCatalogue,
    summary="Reports I can run, with their columns, filters and groupings",
    openapi_extra=screens("RPT-01"),
)
async def list_reports(service: Service) -> ReportCatalogue:
    """Only reports the caller's role may open and the workspace's country pack has; columns the
    role may not see (costs, receivable amounts) are left out; labels follow the pack."""
    return await service.catalogue()


@router.get(
    "/{key}",
    response_model=ReportData,
    summary="A report's rows, group subtotals and totals",
    openapi_extra=screens(*(f"RPT-{n:02d}" for n in range(2, 15))),
)
async def get_report(
    service: Service,
    response: Response,
    key: Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{1,39}$")],
    filters: Annotated[
        str | None,
        Query(
            max_length=8000,
            description='A JSON object of the report\'s filters, e.g. {"customer_id": "…", '
            '"status": ["open"], "due_date": {"from": "2026-11-01", "to": "2026-11-30"}}',
        ),
    ] = None,
    group_by: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]{0,31}$")] = None,
    sort: Annotated[
        str | None,
        Query(pattern=r"^-?[a-z][a-z0-9_]{0,38}$", description="A column key; `-` for descending"),
    ] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=MAX_LIMIT)] = None,
    groups_only: Annotated[
        bool,
        Query(
            description="Every group's subtotals and the totals, no rows (for charts). Needs "
            "group_by; cursor and limit are ignored."
        ),
    ] = False,  # --- #603
) -> ReportData:
    """Filters, grouping and sort are checked against the report as the caller sees it (422).
    Money is exact (string decimals) with its currency column; base-currency figures use the
    listed rates and stay empty while a rate is missing. Times are in the workspace's zone."""
    response.headers["Cache-Control"] = "no-store"
    return await service.data(
        key,
        filters=filters,
        group_by=group_by,
        sort=sort,
        cursor=cursor,
        limit=limit,
        groups_only=groups_only,
    )


# --- #99 report questions
from app.api.deps import get_report_question_service, require, require_ai  # noqa: E402
from app.core.ai_features import AIFeature  # noqa: E402
from app.core.permissions import Permission  # noqa: E402
from app.schemas.report_question import ReportAskCreate, ReportAskRead  # noqa: E402
from app.services.report_question_service import ReportQuestionService  # noqa: E402


@router.post(
    "/ask",
    response_model=ReportAskRead,
    operation_id="ask_report_question",
    summary="Answer a question with a report and its filters",
    openapi_extra=screens("RPT-01", "RPT-02"),
    dependencies=[
        Depends(require(Permission.TRADE_READ)),
        Depends(require_ai(AIFeature.REPORT_QUESTIONS)),
    ],
)
async def ask_report_question(
    body: ReportAskCreate,
    service: Annotated[ReportQuestionService, Depends(get_report_question_service)],
) -> ReportAskRead:
    """The report, filters, grouping and sort that answer a question, checked against the report
    as the caller sees it. No report data and no SQL: open the query in the report viewer. A model
    failure is a 200 with `status: "failed"` and the way to do it by hand."""
    return await service.ask(body)


# --- end #99


# --- #107 AI highlights on a report
from app.api.deps import get_report_summary_service  # noqa: E402
from app.schemas.report_summary import ReportSummaryCreate, ReportSummaryRead  # noqa: E402
from app.services.report_summary_service import ReportSummaryService  # noqa: E402


@router.post(
    "/{key}/summary",
    response_model=ReportSummaryRead,
    operation_id="summarise_report",
    summary="Three to five highlight lines on a report result",
    openapi_extra=screens(*(f"RPT-{n:02d}" for n in range(2, 15))),
    dependencies=[
        Depends(require(Permission.TRADE_READ)),
        Depends(require_ai(AIFeature.REPORT_QUESTIONS)),
    ],
)
async def summarise_report(
    key: Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{1,39}$")],
    body: ReportSummaryCreate,
    service: Annotated[ReportSummaryService, Depends(get_report_summary_service)],
) -> ReportSummaryRead:
    """Runs the report with the posted query as the caller sees it, works out the facts in code
    (totals, top rows, group shares) and has the model word a selection of them. Each line names
    the rows and the figure it is built from; a line with a number that is not in its fact is
    dropped (`dropped` counts them). Known limits: a fact over 50 rows carries no `row_ids`, and
    numbers spelled out in words are not checked. A model failure is a 200 with no highlights.
    Nothing is stored except the AI run."""
    return await service.summarise(key, body)


# --- end #107


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 750
