"""Cases (BM-168): requests and responses. The service answers the ticket's error codes
(`resolution_note_required`, `transition_not_allowed`, `link_subject_not_found`,
`thread_already_has_case`), so the schemas only check shapes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.constants import (
    CASE_MAX_RESPONSE_HOURS,
    CaseCategory,
    CasePriority,
    CaseSource,
    CaseStatus,
)
from app.schemas.common import StrictModel

Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10000)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
LinkType = Annotated[str, StringConstraints(min_length=1, max_length=32)]


class CaseLinkCreate(StrictModel):
    subject_type: LinkType
    subject_id: uuid.UUID


class CaseCreate(StrictModel):
    party_id: uuid.UUID
    category: CaseCategory
    priority: CasePriority = CasePriority.NORMAL
    subject: Subject
    description: Description | None = None
    owner_id: uuid.UUID | None = None
    links: Annotated[list[CaseLinkCreate], Field(max_length=20)] = Field(default_factory=list)


class CaseUpdate(StrictModel):
    category: CaseCategory | None = None
    priority: CasePriority | None = None
    subject: Subject | None = None
    description: Description | None = None
    # Send null to take the owner off.
    owner_id: uuid.UUID | None = None


class CaseTransition(StrictModel):
    to: CaseStatus
    resolution_note: Note | None = None


class CaseFromThread(StrictModel):
    category: CaseCategory
    priority: CasePriority = CasePriority.NORMAL
    subject: Subject | None = None


class CaseLinkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    ref: str | None = None


class CaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ref: str
    party_id: uuid.UUID
    party_name: str | None
    category: CaseCategory
    priority: CasePriority
    subject: str
    description: str | None
    owner_id: uuid.UUID | None
    owner_name: str | None
    source: CaseSource
    message_thread_id: uuid.UUID | None
    status: CaseStatus
    resolution_note: str | None
    due_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    overdue: bool
    links: list[CaseLinkRead]
    version: int
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CaseSettingsUpdate(StrictModel):
    """Hours to respond per priority; a priority left out keeps its default."""

    response_hours: dict[CasePriority, Annotated[int, Field(ge=1, le=CASE_MAX_RESPONSE_HOURS)]]


class CaseSettingsRead(BaseModel):
    response_hours: dict[CasePriority, int]
    version: int
