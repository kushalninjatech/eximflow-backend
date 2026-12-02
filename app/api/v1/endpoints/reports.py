"""Reports (RPT-01…RPT-09, ADR 0109): the catalogue and a report's data. Export a report with
`POST /exports {report, filters, group_by, sort, format}`; save a view with
`POST /saved-views {page: "report:<key>", filters, group_by}`."""

from __future__ import annotations

from typing import Annotated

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
) -> ReportData:
    """Filters, grouping and sort are checked against the report as the caller sees it (422).
    Money is exact (string decimals) with its currency column; base-currency figures use the
    listed rates and stay empty while a rate is missing. Times are in the workspace's zone."""
    response.headers["Cache-Control"] = "no-store"
    return await service.data(
        key, filters=filters, group_by=group_by, sort=sort, cursor=cursor, limit=limit
    )
