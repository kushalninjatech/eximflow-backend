"""Report schedules (RPT-15, ADR 0393) — thin. Readable with `trade:read`; changed by their
creator or a workspace admin (`settings:manage`)."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import get_idempotency_service, get_report_schedule_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.pagination import Page
from app.schemas.report_schedules import (
    ReportScheduleCreate,
    ReportScheduleRead,
    ReportScheduleUpdate,
    ScheduleStatus,
)
from app.services.idempotency_service import IdempotencyService
from app.services.report_schedule_service import ReportScheduleService

router = APIRouter(prefix="/report-schedules", tags=["reports"])

READ = [Depends(require(Permission.TRADE_READ))]
SCREENS = screens("RPT-15")
Service = Annotated[ReportScheduleService, Depends(get_report_schedule_service)]
IfMatch = Annotated[str | None, Header()]


@router.get(
    "",
    response_model=Page[ReportScheduleRead],
    dependencies=READ,
    summary="Report schedules of the workspace, by name",
    openapi_extra=SCREENS,
)
async def list_report_schedules(
    service: Service,
    report_key: str | None = None,
    dashboard_id: uuid.UUID | None = None,
    status: ScheduleStatus | None = None,
    include_archived: Annotated[
        bool, Query(description="Also list archived schedules (workspace admins).")
    ] = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[ReportScheduleRead]:
    """Filter by the report or dashboard they send, or by status."""
    return await service.list(
        report_key=report_key,
        dashboard_id=dashboard_id,
        status=status,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "",
    response_model=ReportScheduleRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=READ,
    summary="Schedule a report or dashboard by email",
    openapi_extra=SCREENS,
)
async def create_report_schedule(
    body: ReportScheduleCreate,
    request: Request,
    response: Response,
    service: Service,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> ReportScheduleRead:
    """Members only: `active` at once. Any outside address: `pending_approval` until a person
    approves it in Approvals (`approve_report_schedule`)."""
    created = await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.create(body),
        model=ReportScheduleRead,
        reload=service.get,
    )
    response.headers["ETag"] = etag_for(created.version)
    return created


@router.get(
    "/{report_schedule_id}",
    response_model=ReportScheduleRead,
    dependencies=READ,
    summary="A report schedule",
    openapi_extra=SCREENS,
)
async def get_report_schedule(
    report_schedule_id: uuid.UUID, response: Response, service: Service
) -> ReportScheduleRead:
    schedule = await service.get(report_schedule_id)
    response.headers["ETag"] = etag_for(schedule.version)
    return schedule


@router.patch(
    "/{report_schedule_id}",
    response_model=ReportScheduleRead,
    dependencies=READ,
    summary="Change a report schedule",
    openapi_extra=SCREENS,
)
async def update_report_schedule(
    report_schedule_id: uuid.UUID,
    body: ReportScheduleUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> ReportScheduleRead:
    """A change to the target, format, outside recipients, subject or message of a schedule
    with outside recipients asks for a new approval; the cadence and name don't."""
    schedule = await service.update(
        report_schedule_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(schedule.version)
    return schedule


@router.delete(
    "/{report_schedule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=READ,
    summary="Archive a report schedule",
    openapi_extra=SCREENS,
)
async def archive_report_schedule(
    report_schedule_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(report_schedule_id, expected_version=parse_if_match(if_match))


@router.post(
    "/{report_schedule_id}/pause",
    response_model=ReportScheduleRead,
    dependencies=READ,
    summary="Pause a report schedule",
    openapi_extra=SCREENS,
)
async def pause_report_schedule(
    report_schedule_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> ReportScheduleRead:
    schedule = await service.pause(report_schedule_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(schedule.version)
    return schedule


@router.post(
    "/{report_schedule_id}/resume",
    response_model=ReportScheduleRead,
    dependencies=READ,
    summary="Resume a paused report schedule",
    openapi_extra=SCREENS,
)
async def resume_report_schedule(
    report_schedule_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> ReportScheduleRead:
    schedule = await service.resume(report_schedule_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(schedule.version)
    return schedule


@router.post(
    "/{report_schedule_id}/restore",
    response_model=ReportScheduleRead,
    dependencies=READ,
    summary="Restore an archived report schedule",
    openapi_extra=SCREENS,
)
async def restore_report_schedule(
    report_schedule_id: uuid.UUID, response: Response, service: Service, if_match: IfMatch = None
) -> ReportScheduleRead:
    """It returns to the status it had (`active`, `paused`, `pending_approval`...)."""
    schedule = await service.restore(report_schedule_id, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(schedule.version)
    return schedule


# --- #281 schedule runs
from app.api.deps.report_schedule_runs import get_report_schedule_runner  # noqa: E402
from app.schemas.report_schedules import ScheduleRunRead  # noqa: E402
from app.services.report_schedule_runner import ReportScheduleRunner  # noqa: E402

Runner = Annotated[ReportScheduleRunner, Depends(get_report_schedule_runner)]


@router.post(
    "/{report_schedule_id}/send-now",
    response_model=ScheduleRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=READ,
    summary="Send a report schedule now",
    openapi_extra=SCREENS,
    operation_id="send_report_schedule_now",
)
async def send_report_schedule_now(
    report_schedule_id: uuid.UUID,
    request: Request,
    service: Service,
    runner: Runner,
    idempotency_key: Annotated[str | None, Header()] = None,
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> ScheduleRunRead:
    """Runs it in this request (`manual`) for an active or paused schedule, without moving its
    next run; its creator or a workspace admin, at most 5 times an hour (429
    `send_now_limited`)."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=None,
        status=status.HTTP_202_ACCEPTED,
        call=lambda: service.send_now(report_schedule_id, runner),
        model=ScheduleRunRead,
    )


@router.get(
    "/{report_schedule_id}/runs",
    response_model=Page[ScheduleRunRead],
    dependencies=READ,
    summary="The run log of a report schedule, newest first",
    openapi_extra=SCREENS,
    operation_id="list_report_schedule_runs",
)
async def list_report_schedule_runs(
    report_schedule_id: uuid.UUID,
    service: Service,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[ScheduleRunRead]:
    return await service.runs(report_schedule_id, cursor=cursor, limit=limit)


# --- end #281


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1720
