"""Messages from records, the communication log and message templates — thin
(MSG-01, MSG-02, SHP-03l, PTY-03j; ADRs 0096, 0097).

Sending needs `approvals:decide` (the person sending is the approval) and write access to the
record it is sent from; templates are workspace settings (`settings:manage` to change them).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.api.deps import (
    get_idempotency_service,
    get_message_service,
    get_message_template_service,
    require,
)
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.message_constants import MessageChannel, MessagePurpose
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.schemas.messaging import (
    CommunicationLog,
    MergeFieldGroup,
    MessageCreate,
    MessageTemplateCreate,
    MessageTemplatePage,
    MessageTemplateRead,
    MessageTemplateUpdate,
    OutboundMessageRead,
    TemplateRenderRead,
    TemplateRenderRequest,
)
from app.services.idempotency_service import IdempotencyService
from app.services.message_service import MessageService
from app.services.message_template_service import MessageTemplateService

router = APIRouter(tags=["messages"])

READ = [Depends(require(Permission.TRADE_READ))]
SEND = [Depends(require(Permission.APPROVALS_DECIDE))]
MANAGE = [Depends(require(Permission.SETTINGS_MANAGE))]

# ---------------------------------------------------------------- messages


@router.post(
    "/messages",
    response_model=OutboundMessageRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=SEND,
    openapi_extra=screens("MSG-01"),
)
async def send_message(
    body: MessageCreate,
    request: Request,
    idempotency_key: Annotated[str | None, Header()] = None,
    service: MessageService = Depends(get_message_service),
    idempotency: IdempotencyService = Depends(get_idempotency_service),
) -> OutboundMessageRead:
    """Send email or WhatsApp from any record to its party's contacts. Queued through the outbox
    with an undo window (`POST /outbox/{id}/undo`), or until `send_at`."""
    return await idempotency.run(
        idempotency_key,
        method="POST",
        path=request.url.path,
        body=body,
        status=status.HTTP_201_CREATED,
        call=lambda: service.send(body),
        model=OutboundMessageRead,
    )


@router.get(
    "/messages",
    response_model=CommunicationLog,
    dependencies=READ,
    openapi_extra=screens("PTY-03j", "SHP-03l"),
)
async def list_communication_log(
    subject_type: SubjectType,
    subject_id: uuid.UUID,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: MessageService = Depends(get_message_service),
) -> CommunicationLog:
    """The record's communication log: messages sent from it and received about it."""
    return await service.log(subject_type, subject_id, cursor=cursor, limit=limit)


# ---------------------------------------------------------------- message templates


@router.get(
    "/message-templates",
    response_model=MessageTemplatePage,
    dependencies=READ,
    openapi_extra=screens("MSG-02"),
)
async def list_message_templates(
    purpose: MessagePurpose | None = None,
    channel: MessageChannel | None = None,
    subject_type: SubjectType | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    service: MessageTemplateService = Depends(get_message_template_service),
) -> MessageTemplatePage:
    return await service.list(
        purpose=purpose,
        channel=channel,
        subject_type=subject_type,
        include_archived=include_archived,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/message-templates/merge-fields",
    response_model=list[MergeFieldGroup],
    dependencies=READ,
    openapi_extra=screens("MSG-02"),
)
async def list_merge_fields() -> list[MergeFieldGroup]:
    """The merge fields a template may use (`{{ shipment.vessel }}`)."""
    return MessageTemplateService.catalogue()


@router.post(
    "/message-templates",
    response_model=MessageTemplateRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=MANAGE,
    openapi_extra=screens("MSG-02"),
)
async def create_message_template(
    body: MessageTemplateCreate,
    response: Response,
    service: MessageTemplateService = Depends(get_message_template_service),
) -> MessageTemplateRead:
    template = await service.create(body)
    response.headers["ETag"] = etag_for(template.version)
    return template


@router.get(
    "/message-templates/{message_template_id}",
    response_model=MessageTemplateRead,
    dependencies=READ,
    openapi_extra=screens("MSG-02"),
)
async def get_message_template(
    message_template_id: uuid.UUID,
    response: Response,
    service: MessageTemplateService = Depends(get_message_template_service),
) -> MessageTemplateRead:
    template = await service.get(message_template_id)
    response.headers["ETag"] = etag_for(template.version)
    return template


@router.patch(
    "/message-templates/{message_template_id}",
    response_model=MessageTemplateRead,
    dependencies=MANAGE,
    openapi_extra=screens("MSG-02"),
)
async def update_message_template(
    message_template_id: uuid.UUID,
    body: MessageTemplateUpdate,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    service: MessageTemplateService = Depends(get_message_template_service),
) -> MessageTemplateRead:
    template = await service.update(
        message_template_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(template.version)
    return template


@router.delete(
    "/message-templates/{message_template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=MANAGE,
    openapi_extra=screens("MSG-02"),
)
async def archive_message_template(
    message_template_id: uuid.UUID,
    if_match: Annotated[str | None, Header()] = None,
    service: MessageTemplateService = Depends(get_message_template_service),
) -> Response:
    await service.archive(message_template_id, expected_version=parse_if_match(if_match))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/message-templates/{message_template_id}/render",
    response_model=TemplateRenderRead,
    dependencies=READ,
    openapi_extra=screens("MSG-02"),
)
async def render_message_template(
    message_template_id: uuid.UUID,
    body: TemplateRenderRequest,
    service: MessageTemplateService = Depends(get_message_template_service),
) -> TemplateRenderRead:
    """The template filled from a record's master data; fields without a value are listed in
    `missing` and shown as `[missing: …]`, never invented."""
    return await service.render(message_template_id, body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 610
