"""AI suggestions (#179, ADR 0080 amendment) — thin.

What the AI twins propose for a record waits here for a person: accept (the twin's applier writes
it to the record) or dismiss. Deciding is the manual path itself, so these routes are not
AI-gated. Permissions follow each subject type (the twin registers them; otherwise the subject
registry's, else `trade:write` / `trade:read`): a list holds only the subject types the caller may
read. No status means "clear" or "final".
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query

from app.api.deps import get_ai_suggestion_service
from app.api.screens import screens
from app.schemas.ai_suggestion import (
    AISuggestionDismiss,
    AISuggestionPage,
    AISuggestionRead,
    AISuggestionStatus,
)
from app.services.ai_suggestion_service import AISuggestionService

router = APIRouter(prefix="/ai/suggestions", tags=["ai"])

Service = Annotated[AISuggestionService, Depends(get_ai_suggestion_service)]
SCREENS = screens("AI-09")


@router.get(
    "",
    operation_id="list_ai_suggestions",
    response_model=AISuggestionPage,
    summary="List AI suggestions, for one record or by status",
    openapi_extra=SCREENS,
)
async def list_ai_suggestions(
    service: Service,
    subject_type: Annotated[
        str | None, Query(pattern=r"^[a-z][a-z0-9_]{0,39}$", description="Record kind.")
    ] = None,
    subject_id: uuid.UUID | None = None,
    suggestion_status: Annotated[AISuggestionStatus | None, Query(alias="status")] = None,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> AISuggestionPage:
    """Newest first, each with the evidence it was read from and its confidence."""
    return await service.list(
        subject_type=subject_type,
        subject_id=subject_id,
        status=suggestion_status,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/{ai_suggestion_id}/accept",
    operation_id="accept_ai_suggestion",
    response_model=AISuggestionRead,
    summary="Accept an AI suggestion: write it to its record",
    openapi_extra=SCREENS,
)
async def accept_ai_suggestion(
    ai_suggestion_id: uuid.UUID,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> AISuggestionRead:
    """`If-Match` is the record's ETag where the record is versioned (412 when stale, 428 when
    missing). 403 without the subject type's decide permission; 404 `ai_suggestion_not_found`; 409 `ai_suggestion_already_decided` /
    `ai_suggestion_no_applier`."""
    return await service.accept(ai_suggestion_id, if_match=if_match)


@router.post(
    "/{ai_suggestion_id}/dismiss",
    operation_id="dismiss_ai_suggestion",
    response_model=AISuggestionRead,
    summary="Dismiss an AI suggestion, optionally saying why",
    openapi_extra=SCREENS,
)
async def dismiss_ai_suggestion(
    ai_suggestion_id: uuid.UUID, service: Service, body: AISuggestionDismiss | None = None
) -> AISuggestionRead:
    """The record is not changed. 403 without the subject type's decide permission; 404
    `ai_suggestion_not_found`; 409
    `ai_suggestion_already_decided`."""
    return await service.dismiss(ai_suggestion_id, body or AISuggestionDismiss())


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1740
