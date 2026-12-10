"""Desk cases: what AI plans on a record, its turns and why, and a person's controls (ADR 0211).

Screens AI-10 (Next steps panel on shipment, invoice and enquiry) and AI-11 (Desk case view).
Reads work with AI off (cases opened earlier stay readable); waking a case needs its desk's AI
switch (409 `ai_feature_disabled`). Thin: validate, call the service.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_desk_case_service, require
from app.api.screens import screens
from app.core.desk_constants import DeskCaseStatus, DeskKey
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.schemas.auth import CurrentUser
from app.schemas.desk import (
    DeskCasePage,
    DeskCasePause,
    DeskCaseRead,
    DeskTurnPage,
    DeskWakeRead,
)
from app.services.desk_case_service import DeskCaseService

router = APIRouter(prefix="/desk-cases", tags=["desk cases"])

READ = require(Permission.TRADE_READ)
# Steering also needs the write permission of the case's record kind (checked in the service).
STEER = require(Permission.TRADE_READ)
Service = Annotated[DeskCaseService, Depends(get_desk_case_service)]


def _if_match(value: str | None) -> int | None:
    return parse_if_match(value) if value is not None else None


@router.get(
    "",
    response_model=DeskCasePage,
    summary="List desk cases",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def list_desk_cases(
    service: Service,
    current: CurrentUser = Depends(READ),
    desk: DeskKey | None = None,
    subject_type: SubjectType | None = None,
    subject_id: uuid.UUID | None = None,
    case_status: Annotated[DeskCaseStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> DeskCasePage:
    """Cases of the record kinds the caller may read; filter by record for its Next steps."""
    return await service.list(
        current,
        desk=desk,
        subject_type=subject_type,
        subject_id=subject_id,
        status=case_status,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/{case_id}",
    response_model=DeskCaseRead,
    summary="Get a desk case",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def get_desk_case(
    case_id: uuid.UUID,
    response: Response,
    service: Service,
    current: CurrentUser = Depends(READ),
) -> DeskCaseRead:
    case = await service.get(case_id, current)
    response.headers["ETag"] = etag_for(case.version)
    return case


@router.get(
    "/{case_id}/turns",
    response_model=DeskTurnPage,
    summary="List a desk case's turns",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def list_desk_case_turns(
    case_id: uuid.UUID,
    service: Service,
    current: CurrentUser = Depends(READ),
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> DeskTurnPage:
    """Newest first: what woke the case, the plan, the candidates, what was chosen and why."""
    return await service.turns(case_id, current, cursor=cursor, limit=limit)


@router.post(
    "/{case_id}/pause",
    response_model=DeskCaseRead,
    summary="Pause AI on a record",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def pause_desk_case(
    case_id: uuid.UUID,
    body: DeskCasePause,
    response: Response,
    service: Service,
    current: CurrentUser = Depends(STEER),
    if_match: Annotated[str | None, Header()] = None,
) -> DeskCaseRead:
    case = await service.pause(case_id, current, body, expected_version=_if_match(if_match))
    response.headers["ETag"] = etag_for(case.version)
    return case


@router.post(
    "/{case_id}/resume",
    response_model=DeskCaseRead,
    summary="Resume AI on a record",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def resume_desk_case(
    case_id: uuid.UUID,
    response: Response,
    service: Service,
    current: CurrentUser = Depends(STEER),
    if_match: Annotated[str | None, Header()] = None,
) -> DeskCaseRead:
    case = await service.resume(case_id, current, expected_version=_if_match(if_match))
    response.headers["ETag"] = etag_for(case.version)
    return case


@router.post(
    "/{case_id}/wake",
    response_model=DeskWakeRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ask AI to look at a record now",
    openapi_extra=screens("AI-10", "AI-11"),
)
async def wake_desk_case(
    case_id: uuid.UUID,
    service: Service,
    current: CurrentUser = Depends(STEER),
) -> DeskWakeRead:
    """The next turn runs shortly (it's queued, never run inside the request)."""
    return await service.wake(case_id, current)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 520
