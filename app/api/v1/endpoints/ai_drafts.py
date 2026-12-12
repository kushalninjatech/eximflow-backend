"""Draft with AI on editors (ADR 0456 "Draft with AI"; #94; screen AI-09) — thin.

`POST /ai/drafts` needs the `form_drafts` switch on (409 `ai_feature_disabled` while it is off,
paused or the deployment runs in shadow). It saves nothing to the record: the person reviews the
drafted fields and saves through the normal form, then reports the outcome (not AI-gated).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import (
    CurrentUser,
    get_ai_draft_service,
    get_current_user,
    require_ai,
    require_any,
)
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.schemas.ai_draft import AIDraftCreate, AIDraftKindRead, AIDraftOutcome, AIDraftRead
from app.services.ai_draft_service import DRAFT_PERMISSIONS, AIDraftService, kinds

router = APIRouter(prefix="/ai/drafts", tags=["ai"])
# --- #879: any permission that may draft some kind; the service checks the kind's own.
DRAFT_GATE = Depends(require_any(*sorted(DRAFT_PERMISSIONS)))


@router.post(
    "",
    operation_id="create_ai_draft",
    response_model=AIDraftRead,
    dependencies=[
        DRAFT_GATE,
        Depends(require_ai(AIFeature.FORM_DRAFTS)),
    ],
    summary="Draft the empty fields of a form with AI, each with its evidence",
    openapi_extra=screens("AI-09"),
)
async def create_ai_draft(
    body: AIDraftCreate, service: Annotated[AIDraftService, Depends(get_ai_draft_service)]
) -> AIDraftRead:
    """Values come with a verbatim quote from the source (or the record they come from) and a
    confidence; prices, customers and products come from your records, never from the source.
    Fields already filled in `current` are never offered. Kind `message` writes the composer's
    `subject` (email only; `current.channel`) and `body` and never states a figure, link or
    address the source or instruction doesn't (`unsupported_fact`). A scanned document is read
    by OCR, else from its page images (`evidence[].verified` false). Each kind needs the
    permission that saves its form (`GET /ai/drafts/kinds` lists yours). 403 permission,
    `draft_kind_forbidden` or `costs_hidden`, 404
    subject or source, 409 `ai_feature_disabled` / `document_not_ready`, 422
    `draft_source_required` / `draft_subject_unsupported` / `document_no_text` / `draft_failed`,
    503 `draft_deferred`."""
    return await service.create(body)


@router.get(
    "/kinds",
    operation_id="list_ai_draft_kinds",
    response_model=list[AIDraftKindRead],
    dependencies=[DRAFT_GATE],
    summary="List the forms Draft with AI can fill and their fields",
    openapi_extra=screens("AI-09"),
)
async def list_ai_draft_kinds(
    current: Annotated[CurrentUser, Depends(get_current_user)],
) -> list[AIDraftKindRead]:
    """Only the kinds your role may draft (a kind needs the permission that saves its form).
    Form paths; list items are written with `*` (for example `lines.*.quantity`)."""
    return kinds(current.permissions)


@router.post(
    "/{draft_id}/outcome",
    operation_id="record_ai_draft_outcome",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[DRAFT_GATE],
    summary="Record whether a drafted form was saved or discarded",
    openapi_extra=screens("AI-09"),
)
async def record_ai_draft_outcome(
    draft_id: uuid.UUID,
    body: AIDraftOutcome,
    service: Annotated[AIDraftService, Depends(get_ai_draft_service)],
) -> Response:
    """Only your own draft (404 `ai_draft_not_found` otherwise); 403 `draft_kind_forbidden` when
    your role may no longer draft its kind; 409 `draft_already_decided`;
    422 `draft_outcome_invalid` for repeated, overlapping or too many paths."""
    await service.outcome(draft_id, body)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1580
