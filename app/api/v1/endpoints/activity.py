"""Audit log, activity feed and numbering series."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Path, Query

from app.api.deps import (
    get_activity_service,
    get_current_user,
    get_numbering_service,
    require,
)
from app.api.screens import screens
from app.core.http import parse_if_match
from app.core.permissions import Permission
from app.schemas.activity import (
    AuditEntryRead,
    EventRead,
    NumberingSeriesRead,
    NumberingSeriesWrite,
    NumberPreview,
)
from app.schemas.pagination import Page
from app.services.activity_service import ActivityService
from app.services.numbering_service import NumberingService

router = APIRouter(tags=["activity"])

SeriesKey = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{1,39}$")]
Limit = Annotated[int | None, Query(ge=1, le=200)]


@router.get(
    "/audit",
    response_model=Page[AuditEntryRead],
    dependencies=[Depends(get_current_user)],
    summary="History: field-level changes, of one record or (audit:read) of the workspace",
    openapi_extra=screens("W-06"),
)
async def audit_log(
    subject_type: Annotated[str | None, Query(max_length=64)] = None,
    subject_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: ActivityService = Depends(get_activity_service),
) -> Page[AuditEntryRead]:
    return await service.history(
        subject_type=subject_type,
        subject_id=subject_id,
        actor_id=actor_id,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/activity",
    response_model=Page[EventRead],
    dependencies=[Depends(require(Permission.TRADE_READ))],
    openapi_extra=screens("HOM-01", "HOM-03"),
)
async def activity_feed(
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Limit = None,
    service: ActivityService = Depends(get_activity_service),
) -> Page[EventRead]:
    return await service.feed(
        subject_type=subject_type, subject_id=subject_id, cursor=cursor, limit=limit
    )


@router.get(
    "/numbering-series",
    response_model=list[NumberingSeriesRead],
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("SET-09"),
)
async def list_numbering_series(
    service: NumberingService = Depends(get_numbering_service),
) -> list[NumberingSeriesRead]:
    return await service.list()


@router.put(
    "/numbering-series/{key}",
    response_model=NumberingSeriesRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    openapi_extra=screens("SET-09"),
)
async def put_numbering_series(
    key: SeriesKey,
    body: NumberingSeriesWrite,
    if_match: Annotated[str | None, Header()] = None,
    service: NumberingService = Depends(get_numbering_service),
) -> NumberingSeriesRead:
    expected = parse_if_match(if_match) if if_match is not None else None
    return await service.upsert(key, body, expected_version=expected)


@router.get(
    "/numbering-series/{key}/preview",
    response_model=NumberPreview,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("SET-09"),
)
async def preview_number(
    key: SeriesKey, service: NumberingService = Depends(get_numbering_service)
) -> NumberPreview:
    return await service.preview(key)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 240
