"""Schemas of the sub-resources every record page gets: tasks, comments, files, interactions, the
record reference they hang off, and archive conflicts (ADRs 0074, 0075)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core import copy
from app.core.document_constants import DocumentStatus
from app.core.record_constants import (
    COMMENT_MAX_CHARS,
    MAX_CHECKLIST_ITEMS,
    MAX_MENTIONS,
    InteractionDirection,
    InteractionKind,
    TaskPriority,
)
from app.core.shipment_constants import TaskAssigneeType, TaskSource, TaskStatus
from app.core.subjects import SubjectType
from app.schemas.common import Name, StrictModel

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ChecklistLabel = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
Detail = Annotated[str, Field(max_length=5000)]
AboutType = Annotated[str, StringConstraints(pattern=r"^[a-z_]{2,40}$")]


class SubjectRefRead(BaseModel):
    """The record a sub-resource belongs to, with what a link to it shows."""

    type: SubjectType
    id: uuid.UUID
    label: str
    type_label: str


# ---------------------------------------------------------------- tasks


class ChecklistItemCreate(StrictModel):
    label: ChecklistLabel


class ChecklistItemUpdate(StrictModel):
    label: ChecklistLabel | None = None
    done: bool | None = None
    position: Annotated[int, Field(ge=1, le=MAX_CHECKLIST_ITEMS)] | None = None

    @model_validator(mode="after")
    def _set(self) -> ChecklistItemUpdate:
        for name in ("label", "done", "position"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class ChecklistItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position: int
    label: str
    done: bool
    done_at: datetime | None
    done_by: uuid.UUID | None


class TaskCreate(StrictModel):
    subject_type: SubjectType
    subject_id: uuid.UUID
    title: Name
    detail: Detail | None = None
    assignee_user_id: uuid.UUID | None = None
    due_at: AwareDatetime | None = None
    remind_at: AwareDatetime | None = None
    priority: TaskPriority = TaskPriority.NORMAL
    # What inside the record the task is about (a booking, a document ...), optional.
    about_type: AboutType | None = None
    about_id: uuid.UUID | None = None
    checklist: Annotated[list[ChecklistLabel], Field(max_length=MAX_CHECKLIST_ITEMS)] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def _valid(self) -> TaskCreate:
        if self.subject_type is SubjectType.TASK:
            raise ValueError(copy.TASKS["not_a_record"])
        if (self.about_type is None) != (self.about_id is None):
            raise ValueError(copy.RECORDS["subject_pair"])
        return self


class TaskUpdate(StrictModel):
    title: Name | None = None
    detail: Detail | None = None
    assignee_user_id: uuid.UUID | None = None
    due_at: AwareDatetime | None = None
    remind_at: AwareDatetime | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> TaskUpdate:
        for name in ("title", "status", "priority"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


class TaskRead(BaseModel):
    id: uuid.UUID
    subject: SubjectRefRead | None
    subject_type: SubjectType
    subject_id: uuid.UUID
    about_type: str | None
    about_id: uuid.UUID | None
    title: str
    detail: str | None
    assignee_type: TaskAssigneeType
    assignee_user_id: uuid.UUID | None
    status: TaskStatus
    status_label: str
    priority: TaskPriority
    due_at: datetime | None
    remind_at: datetime | None
    completed_at: datetime | None
    overdue: bool
    source: TaskSource
    checklist: list[ChecklistItemRead]
    checklist_done: int
    checklist_total: int
    archived_at: datetime | None
    version: int
    created_at: datetime
    created_by: uuid.UUID | None


# ---------------------------------------------------------------- comments

CommentBody = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=COMMENT_MAX_CHARS)
]
Mentions = Annotated[list[uuid.UUID], Field(max_length=MAX_MENTIONS)]


class CommentCreate(StrictModel):
    subject_type: SubjectType
    subject_id: uuid.UUID
    body: CommentBody
    # People mentioned with @ (the editor's picker knows their user ids).
    mentioned_user_ids: Mentions = Field(default_factory=list)


class CommentUpdate(StrictModel):
    body: CommentBody
    mentioned_user_ids: Mentions = Field(default_factory=list)


class CommentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    subject_type: SubjectType
    subject_id: uuid.UUID
    author_id: uuid.UUID
    body: str
    mentioned_user_ids: list[uuid.UUID]
    edited_at: datetime | None
    version: int
    created_at: datetime


class CommentRevisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    body: str
    mentioned_user_ids: list[uuid.UUID]
    edited_by: uuid.UUID | None
    replaced_by_version: int
    created_at: datetime


# ---------------------------------------------------------------- files


class FileLinkCreate(StrictModel):
    document_id: uuid.UUID
    subject_type: SubjectType
    subject_id: uuid.UUID
    label: Label | None = None


class FileLinkUpdate(StrictModel):
    label: Label | None


class FileRead(BaseModel):
    """One file on a record. `link_id` is None for a document attached through its own subject
    column (it can't be unlinked here; move the document instead)."""

    link_id: uuid.UUID | None
    via: Literal["link", "document"]
    subject_type: SubjectType
    subject_id: uuid.UUID
    label: str | None
    document_id: uuid.UUID
    document_type_code: str
    status: DocumentStatus
    doc_number: str | None
    version: int
    is_current: bool
    original_filename: str
    mime_type: str
    size_bytes: int
    page_count: int | None
    linked_at: datetime
    linked_by: uuid.UUID | None


# ---------------------------------------------------------------- interactions


class InteractionCreate(StrictModel):
    subject_type: SubjectType
    subject_id: uuid.UUID
    kind: InteractionKind
    direction: InteractionDirection = InteractionDirection.OUTBOUND
    occurred_at: AwareDatetime
    duration_minutes: Annotated[int, Field(ge=0, le=1440)] | None = None
    contact_id: uuid.UUID | None = None
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
    outcome: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    next_step: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = (
        None
    )
    next_step_at: AwareDatetime | None = None
    # --- #319 interactions: also make a task of `next_step_at` (needs it; 422 otherwise).
    create_task: bool = False


class InteractionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    subject_type: SubjectType
    subject_id: uuid.UUID
    kind: InteractionKind
    kind_label: str = ""
    direction: InteractionDirection
    occurred_at: datetime
    duration_minutes: int | None
    contact_id: uuid.UUID | None
    summary: str
    outcome: str | None
    next_step: str | None
    next_step_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    # --- #319 interactions
    version: int = 1
    archived_at: datetime | None = None
    task_id: uuid.UUID | None = None
    created_by_name: str | None = None

    @model_validator(mode="after")
    def _label(self) -> InteractionRead:
        self.kind_label = copy.INTERACTION_KIND_LABELS.get(self.kind.value, self.kind.value)
        return self


# --- #319 interactions
class InteractionUpdate(StrictModel):
    """Correct a logged interaction (its author, within a week). Absent fields stay as they are;
    `outcome`, `next_step`, `next_step_at`, `duration_minutes` and `contact_id` may be cleared."""

    occurred_at: AwareDatetime | None = None
    duration_minutes: Annotated[int, Field(ge=0, le=1440)] | None = None
    contact_id: uuid.UUID | None = None
    summary: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
        | None
    ) = None
    outcome: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    next_step: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = (
        None
    )
    next_step_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _required_stay_set(self) -> InteractionUpdate:
        for name in ("occurred_at", "summary"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be empty.")
        return self


# ---------------------------------------------------------------- archive


class DependentsRead(BaseModel):
    """Open work that keeps a record from being archived (in a 409's `details.dependents`)."""

    subject_type: SubjectType
    label: str
    count: int
    refs: list[str]
