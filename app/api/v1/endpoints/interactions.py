"""Interactions: log a call, meeting, visit or follow-up on any record (ENQ-05, INB-05).

Logged by anyone who may write the record; corrected by its author for a week (`If-Match`);
archived (never deleted) by its author or a workspace admin. `next_step_at` can become a task
(ADR 0398). The list works on one record or across all the records the caller may read.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_interaction_service
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.problem_codes import problems
from app.core.problem_codes.interactions import (
    INTERACTION_ARCHIVED,
    INTERACTION_EDIT_WINDOW_CLOSED,
    INTERACTION_NOT_AUTHOR,
    NEXT_STEP_AT_REQUIRED,
)
from app.core.problem_codes.records import COSTS_HIDDEN, SUBJECT_ARCHIVED
from app.core.record_constants import InteractionKind
from app.core.subjects import SubjectType
from app.schemas.pagination import Page
from app.schemas.records import InteractionCreate, InteractionRead, InteractionUpdate
from app.services.interaction_service import InteractionListQuery, InteractionService

router = APIRouter(prefix="/interactions", tags=["interactions"])

Service = Annotated[InteractionService, Depends(get_interaction_service)]
IfMatch = Annotated[str | None, Header()]


def _etag(response: Response, read: InteractionRead) -> InteractionRead:
    response.headers["ETag"] = etag_for(read.version)
    return read


@router.post(
    "",
    response_model=InteractionRead,
    status_code=status.HTTP_201_CREATED,
    openapi_extra={
        **screens("ENQ-05", "INB-05"),
        **problems(NEXT_STEP_AT_REQUIRED, SUBJECT_ARCHIVED, COSTS_HIDDEN),
    },
)
async def log_interaction(
    body: InteractionCreate, response: Response, service: Service
) -> InteractionRead:
    return _etag(response, await service.log(body))


@router.get(
    "",
    response_model=Page[InteractionRead],
    summary="Interactions on a record, or mine across records, newest first",
    openapi_extra={**screens("ENQ-05", "INB-05"), **problems(COSTS_HIDDEN)},
)
async def list_interactions(
    service: Service,
    subject_type: SubjectType | None = None,
    subject_id: uuid.UUID | None = None,
    created_by: Annotated[
        Literal["me"] | uuid.UUID | None,
        Query(description="`me` or a user id; omitted: everyone's."),
    ] = None,
    kind: Annotated[list[InteractionKind] | None, Query()] = None,
    from_: Annotated[
        date | None, Query(alias="from", description="First day (UTC) of `occurred_at`.")
    ] = None,
    to: Annotated[date | None, Query(description="Last day (UTC) of `occurred_at`.")] = None,
    contact_id: uuid.UUID | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[InteractionRead]:
    return await service.list(
        InteractionListQuery(
            subject_type=subject_type,
            subject_id=subject_id,
            created_by_me=created_by == "me",
            created_by=created_by if isinstance(created_by, uuid.UUID) else None,
            kinds=kind or [],
            occurred_from=from_,
            occurred_to=to,
            contact_id=contact_id,
            include_archived=include_archived,
        ),
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/{interaction_id}",
    response_model=InteractionRead,
    summary="One logged interaction",
    openapi_extra={**screens("ENQ-05", "INB-05"), **problems(COSTS_HIDDEN)},
)
async def get_interaction(
    interaction_id: uuid.UUID, response: Response, service: Service
) -> InteractionRead:
    return _etag(response, await service.get(interaction_id))


@router.patch(
    "/{interaction_id}",
    response_model=InteractionRead,
    summary="Correct a logged interaction (its author, within 7 days)",
    openapi_extra={
        **screens("ENQ-05", "INB-05"),
        **problems(
            INTERACTION_NOT_AUTHOR,
            INTERACTION_EDIT_WINDOW_CLOSED,
            INTERACTION_ARCHIVED,
            SUBJECT_ARCHIVED,
            COSTS_HIDDEN,
        ),
    },
)
async def update_interaction(
    interaction_id: uuid.UUID,
    body: InteractionUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> InteractionRead:
    read = await service.update(interaction_id, body, expected_version=parse_if_match(if_match))
    return _etag(response, read)


@router.delete(
    "/{interaction_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Archive a logged interaction (its follow-up task stays)",
    openapi_extra={
        **screens("ENQ-05", "INB-05"),
        **problems(INTERACTION_NOT_AUTHOR, INTERACTION_ARCHIVED, COSTS_HIDDEN),
    },
)
async def archive_interaction(
    interaction_id: uuid.UUID, service: Service, if_match: IfMatch = None
) -> None:
    await service.archive(interaction_id, expected_version=parse_if_match(if_match))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 720
