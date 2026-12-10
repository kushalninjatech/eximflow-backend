"""Follow-ups: open chases with their next step; snooze or stop one. Thin (ADR 0054).

Reading needs `trade:read`; snooze and stop need `trade:write` and accept `If-Match`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import get_follow_up_service, require
from app.core.compose_constants import OPEN_FOLLOW_UP_STATUSES, FollowUpKind, FollowUpStatus
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.follow_up import FollowUpPage, FollowUpRead, SnoozeRequest, StopRequest
from app.services.follow_up_service import FollowUpService

router = APIRouter(prefix="/follow-ups", tags=["follow-ups"])

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]


def _version(if_match: str | None) -> int | None:
    return parse_if_match(if_match) if if_match else None


@router.get("", response_model=FollowUpPage, dependencies=READ)
async def list_follow_ups(
    status: Annotated[list[FollowUpStatus] | None, Query()] = None,
    shipment_id: uuid.UUID | None = None,
    kind: FollowUpKind | None = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: FollowUpService = Depends(get_follow_up_service),
) -> FollowUpPage:
    """Open chases (open and snoozed) by default, newest first, each with its next step."""
    return await service.search(
        statuses=status or sorted(OPEN_FOLLOW_UP_STATUSES),
        shipment_id=shipment_id,
        kind=kind,
        cursor=cursor,
        limit=limit,
    )


@router.get("/{follow_up_id}", response_model=FollowUpRead, dependencies=READ)
async def get_follow_up(
    follow_up_id: uuid.UUID,
    response: Response,
    service: FollowUpService = Depends(get_follow_up_service),
) -> FollowUpRead:
    found = await service.get(follow_up_id)
    response.headers["ETag"] = etag_for(found.version)
    return found


@router.post("/{follow_up_id}/snooze", response_model=FollowUpRead, dependencies=WRITE)
async def snooze_follow_up(
    follow_up_id: uuid.UUID,
    data: SnoozeRequest,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: FollowUpService = Depends(get_follow_up_service),
) -> FollowUpRead:
    read = await service.snooze(follow_up_id, data, expected_version=_version(if_match))
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.post("/{follow_up_id}/stop", response_model=FollowUpRead, dependencies=WRITE)
async def stop_follow_up(
    follow_up_id: uuid.UUID,
    data: StopRequest,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: FollowUpService = Depends(get_follow_up_service),
) -> FollowUpRead:
    read = await service.stop(follow_up_id, data, expected_version=_version(if_match))
    response.headers["ETag"] = etag_for(read.version)
    return read


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 540
