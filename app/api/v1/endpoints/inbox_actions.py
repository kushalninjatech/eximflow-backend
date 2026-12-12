"""The inbox by hand — thin (INB-01, INB-02, INB-04; ADR 0097): assign, archive and mark read;
reply; save an attachment to a record. The manual twins of Smart inbox."""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.deps import get_idempotency_service, get_inbox_actions_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.document import DocumentRead
from app.schemas.inbox import ThreadSummary
from app.schemas.messaging import AttachmentSave, OutboundMessageRead, ReplyCreate, ThreadUpdate
from app.services.idempotency_service import IdempotencyService
from app.services.inbox_actions_service import InboxActionsService

router = APIRouter(prefix="/inbox", tags=["inbox"])

WRITE = [Depends(require(Permission.TRADE_WRITE))]


@router.patch(
    "/threads/{thread_id}",
    response_model=ThreadSummary,
    dependencies=WRITE,
    openapi_extra=screens("INB-01"),
)
async def update_thread(
    thread_id: uuid.UUID,
    body: ThreadUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: InboxActionsService = Depends(get_inbox_actions_service),
) -> ThreadSummary:
    """Assign the conversation to a member, archive it or mark it read (for the whole team)."""
    thread = await service.update(thread_id, body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(thread.version)
    return thread


@router.post(
    "/threads/{thread_id}/replies",
    response_model=OutboundMessageRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE, Depends(require(Permission.APPROVALS_DECIDE))],
    openapi_extra=screens("INB-04"),
)
async def reply_to_thread(
    thread_id: uuid.UUID,
    body: ReplyCreate,
    request: Request,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: InboxActionsService = Depends(get_inbox_actions_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> OutboundMessageRead:
    """Reply by hand to the conversation's party contact (the manual twin of draft-reply)."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.reply(thread_id, body),
        model=OutboundMessageRead,
    )


@router.post(
    "/messages/{message_id}/attachments/{attachment_id}/save",
    response_model=DocumentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(Permission.DOCUMENTS_WRITE))],
    responses={200: {"model": DocumentRead, "description": "Already saved on that record"}},
    openapi_extra=screens("INB-02"),
)
async def save_message_attachment(
    message_id: uuid.UUID,
    attachment_id: uuid.UUID,
    body: AttachmentSave,
    response: Response,
    service: InboxActionsService = Depends(get_inbox_actions_service),
) -> DocumentRead:
    """Save an email attachment as a document on a record (shipment, order, party, LC...)."""
    result = await service.save_attachment(message_id, attachment_id, body)
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return result.document


# --- #308 cases
from app.api.deps import get_case_service  # noqa: E402
from app.schemas.case import CaseFromThread, CaseRead  # noqa: E402
from app.services.case_service import CaseService  # noqa: E402


@router.post(
    "/threads/{thread_id}/case",
    response_model=CaseRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Open a case from a conversation (one case per conversation)",
    openapi_extra=screens("INB-01", "CAS-01", "CAS-02"),
)
async def create_case_from_thread(
    thread_id: uuid.UUID,
    body: CaseFromThread,
    response: Response,
    service: CaseService = Depends(get_case_service),
) -> CaseRead:
    """The conversation stays linked and its party becomes the case's party."""
    result = await service.create_from_thread(thread_id, body)
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 600
