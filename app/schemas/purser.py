"""Purser API: conversations, questions and answers with citations (BUILD_PROMPT §8.11)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.purser_constants import (
    ConversationStatus,
    PurserMessageStatus,
    PurserRole,
    StopReason,
)
from app.schemas.common import StrictModel
from app.schemas.pagination import Page

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
SkillName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ConversationCreate(StrictModel):
    title: Title | None = None
    # Run this conversation with a skill's active version (its prompt and tool allow-list).
    skill: SkillName | None = None


class AskRequest(StrictModel):
    content: Question
    # BCP-47 tag (a region is reduced to its base); None = the person's own language (#700).
    answer_language: Annotated[str, StringConstraints(min_length=2, max_length=16)] | None = None


class CitationRead(BaseModel):
    type: str
    id: uuid.UUID
    label: str


class ToolCallRead(BaseModel):
    id: str
    name: str
    status: str
    records: list[CitationRead]
    message: str | None = None


class PurserMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    seq: int
    role: PurserRole
    content: str
    status: PurserMessageStatus
    stop_reason: StopReason | None
    tool_calls: list[dict[str, Any]]
    citations: list[CitationRead]
    read_untrusted: bool
    approval_ids: list[uuid.UUID]
    memory_ids: list[uuid.UUID]
    created_at: datetime


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    status: ConversationStatus
    message_count: int
    last_message_at: datetime | None
    skill_id: uuid.UUID | None
    created_at: datetime


class ConversationDetail(ConversationRead):
    messages: list[PurserMessageRead]


class ConversationPage(Page[ConversationRead]):
    pass


class PurserMessagePage(Page[PurserMessageRead]):
    pass
