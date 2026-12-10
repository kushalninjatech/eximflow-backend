"""Comments with @mentions on any record (W-08). Edits keep the earlier text as revisions."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.api.deps import get_comment_service
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.subjects import SubjectType
from app.schemas.pagination import Page
from app.schemas.records import CommentCreate, CommentRead, CommentRevisionRead, CommentUpdate
from app.services.comment_service import CommentService

router = APIRouter(prefix="/comments", tags=["comments"])

Service = Annotated[CommentService, Depends(get_comment_service)]


@router.get(
    "",
    response_model=Page[CommentRead],
    summary="Comments on a record, oldest first",
    openapi_extra=screens("W-08"),
)
async def list_comments(
    subject_type: SubjectType,
    subject_id: uuid.UUID,
    service: Service,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> Page[CommentRead]:
    return await service.list(subject_type, subject_id, cursor=cursor, limit=limit)


@router.post(
    "",
    response_model=CommentRead,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=screens("W-08"),
)
async def create_comment(body: CommentCreate, response: Response, service: Service) -> CommentRead:
    comment = await service.create(body)
    response.headers["ETag"] = etag_for(comment.version)
    return comment


@router.patch(
    "/{comment_id}",
    response_model=CommentRead,
    summary="Edit my comment",
    openapi_extra=screens("W-08"),
)
async def update_comment(
    comment_id: uuid.UUID,
    body: CommentUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> CommentRead:
    comment = await service.update(comment_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(comment.version)
    return comment


@router.delete(
    "/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a comment",
    openapi_extra=screens("W-08"),
)
async def archive_comment(
    comment_id: uuid.UUID, service: Service, if_match: Annotated[str | None, Header()] = None
) -> None:
    await service.archive(comment_id, expected_version=parse_if_match(if_match))


@router.get(
    "/{comment_id}/revisions",
    response_model=list[CommentRevisionRead],
    summary="Edit history of a comment, newest first",
    openapi_extra=screens("W-08"),
)
async def list_comment_revisions(
    comment_id: uuid.UUID, service: Service
) -> list[CommentRevisionRead]:
    return await service.revisions(comment_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 690
