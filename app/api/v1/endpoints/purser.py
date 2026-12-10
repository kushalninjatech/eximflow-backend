"""Purser, the chat assistant (BUILD_PROMPT §8.11). Thin: validate, call the service.

Answers stream live on `GET /api/v1/stream` (`purser.delta`, `purser.tool`, then
`purser.message.completed`); the POST returns the stored answer with its validated citations.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_purser_service, require, require_ai
from app.api.screens import screens
from app.core.ai_features import AIFeature
from app.core.permissions import Permission
from app.schemas.auth import CurrentUser
from app.schemas.purser import (
    AskRequest,
    ConversationCreate,
    ConversationDetail,
    ConversationPage,
    ConversationRead,
    PurserMessagePage,
    PurserMessageRead,
)
from app.services.purser_service import PurserService

router = APIRouter(prefix="/purser", tags=["purser"])

# Any member may use Purser; each tool checks the person's own permissions.
MEMBER = require(Permission.TENANT_READ)
# Asking needs Purser on (ADR 0080); history stays readable while it is off.
PURSER_ON = [Depends(require_ai(AIFeature.PURSER))]
Service = Annotated[PurserService, Depends(get_purser_service)]


@router.post(
    "/conversations",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=PURSER_ON,
    openapi_extra=screens("AI-01"),
)
async def create_conversation(
    body: ConversationCreate, service: Service, user: CurrentUser = Depends(MEMBER)
) -> ConversationRead:
    return await service.create_conversation(user, body)


@router.get("/conversations", response_model=ConversationPage, openapi_extra=screens("AI-01"))
async def list_conversations(
    service: Service,
    user: CurrentUser = Depends(MEMBER),
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    include_archived: bool = False,
) -> ConversationPage:
    return await service.list_conversations(
        user, cursor=cursor, limit=limit, include_archived=include_archived
    )


# Tidying the list is not an AI action: it works with Purser switched off.
@router.post(
    "/conversations/{conversation_id}/archive",
    response_model=ConversationRead,
    openapi_extra=screens("AI-01"),
)
async def archive_conversation(
    conversation_id: uuid.UUID, service: Service, user: CurrentUser = Depends(MEMBER)
) -> ConversationRead:
    return await service.archive_conversation(user, conversation_id)


@router.post(
    "/conversations/{conversation_id}/restore",
    response_model=ConversationRead,
    openapi_extra=screens("AI-01"),
)
async def restore_conversation(
    conversation_id: uuid.UUID, service: Service, user: CurrentUser = Depends(MEMBER)
) -> ConversationRead:
    return await service.restore_conversation(user, conversation_id)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetail,
    openapi_extra=screens("AI-01"),
)
async def get_conversation(
    conversation_id: uuid.UUID, service: Service, user: CurrentUser = Depends(MEMBER)
) -> ConversationDetail:
    return await service.get_conversation(user, conversation_id)


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=PurserMessagePage,
    openapi_extra=screens("AI-01"),
)
async def list_messages(
    conversation_id: uuid.UUID,
    service: Service,
    user: CurrentUser = Depends(MEMBER),
    cursor: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> PurserMessagePage:
    return await service.messages(user, conversation_id, cursor=cursor, limit=limit)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=PurserMessageRead,
    dependencies=PURSER_ON,
    openapi_extra=screens("AI-01"),
)
async def ask(
    conversation_id: uuid.UUID,
    body: AskRequest,
    service: Service,
    user: CurrentUser = Depends(MEMBER),
) -> PurserMessageRead:
    return await service.ask(user, conversation_id, body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 640
