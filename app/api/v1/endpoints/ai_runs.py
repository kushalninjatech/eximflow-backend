"""AI activity (screen AI-13): every model run with its job, outcome, model, prompt version,
tokens, cost and calls, across the workspace and on one record. Read-only and thin.
Never returns what a run read or produced: ids, labels, counts and short codes only."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import get_ai_run_query_service, require
from app.api.screens import screens
from app.core import copy
from app.core.constants import AIRunStatus
from app.core.desk_constants import DeskKey
from app.core.exceptions import BadRequestError
from app.core.pagination import MAX_LIMIT
from app.core.permissions import Permission
from app.schemas.ai_run_views import AIRunDetailRead, AIRunMode, AIRunOutcome, AIRunPage
from app.services.ai_run_query_service import AIRunFilters, AIRunQueryService

router = APIRouter(
    prefix="/ai",
    tags=["ai"],
    dependencies=[Depends(require(Permission.TRADE_READ))],
)

Service = Annotated[AIRunQueryService, Depends(get_ai_run_query_service)]
Slug = Annotated[str, Query(pattern=r"^[a-z_]{1,40}$")]
Cursor = Annotated[str | None, Query(max_length=512, description="`next_cursor` of the last page.")]
Limit = Annotated[int | None, Query(ge=1, le=MAX_LIMIT)]


@router.get(
    "/runs",
    response_model=AIRunPage,
    operation_id="list_ai_runs",
    summary="AI runs, newest first",
    openapi_extra=screens("AI-13"),
)
async def list_ai_runs(
    service: Service,
    job: Slug | None = None,
    desk: DeskKey | None = None,
    outcome: AIRunOutcome | None = None,
    status: AIRunStatus | None = None,
    mode: AIRunMode | None = None,
    subject_type: Slug | None = None,
    subject_id: uuid.UUID | None = None,
    cursor: Cursor = None,
    limit: Limit = None,
) -> AIRunPage:
    """A page of runs. With a filter on what a run led to (`outcome`, `desk`, `mode`) a page can be
    shorter than `limit` while `next_cursor` is set: keep paging until it is null."""
    if (subject_type is None) != (subject_id is None):
        raise BadRequestError(copy.AI_RUN_ERRORS["subject_pair"])
    filters = AIRunFilters(
        job=job,
        desk=desk.value if desk else None,
        outcome=outcome,
        status=status,
        mode=mode,
        subject=(subject_type, subject_id) if subject_type and subject_id else None,
    )
    return await service.list_runs(filters, cursor=cursor, limit=limit)


@router.get(
    "/runs/{ai_run_id}",
    response_model=AIRunDetailRead,
    operation_id="get_ai_run",
    summary="One AI run with its provider calls and linked records",
    openapi_extra=screens("AI-13"),
)
async def get_ai_run(ai_run_id: Annotated[uuid.UUID, Path()], service: Service) -> AIRunDetailRead:
    return await service.get_run(ai_run_id)


@router.get(
    "/activity",
    response_model=AIRunPage,
    operation_id="list_ai_activity",
    summary="What the AI did on one record",
    openapi_extra=screens("AI-13"),
)
async def list_ai_activity(
    service: Service,
    subject_type: Annotated[str, Query(pattern=r"^[a-z_]{1,40}$")],
    subject_id: Annotated[uuid.UUID, Query()],
    cursor: Cursor = None,
    limit: Limit = None,
) -> AIRunPage:
    """Runs about that record (its `shipment_id` or subject references), newest first."""
    filters = AIRunFilters(subject=(subject_type, subject_id))
    return await service.list_runs(filters, cursor=cursor, limit=limit)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1180
