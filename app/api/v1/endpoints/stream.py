"""Live event stream (SSE) per user: activity, approval queue changes (ADR 0028)."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse

from app.api.deps import get_stream_service, require
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.services.stream_service import StreamService

router = APIRouter(tags=["stream"])

CAN_STREAM = require(Permission.TENANT_READ)


@router.get(
    "/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream(
    current: CurrentUser = Depends(CAN_STREAM),
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    # For clients that can't set headers on reconnect.
    last_event_id_param: Annotated[str | None, Query(alias="last_event_id")] = None,
    service: StreamService = Depends(get_stream_service),
) -> StreamingResponse:
    return StreamingResponse(
        service.events(current, last_event_id or last_event_id_param),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 550
