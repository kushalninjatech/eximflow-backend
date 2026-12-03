"""Playbooks (ADR 0390, TSK-03): reusable task templates with dates relative to a shipment's anchors.

A step's `assignee` is `null`, the literal `"owner"` (the shipment's owner, resolved when the
playbook is applied) or a member's user id; that the id is an active member is the service's 422
`assignee_not_member`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.record_constants import PlaybookAnchor, TaskPriority
from app.schemas.common import StrictModel
from app.schemas.pagination import Page

OWNER = "owner"
MAX_STEPS = 50
MAX_CHECKLIST = 30
DEFAULT_AT_HOUR = 10

PlaybookName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
PlaybookDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
AppliesTo = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
StepTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ChecklistLine = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
OffsetDays = Annotated[int, Field(ge=-365, le=365, description="-7 = a week before the anchor.")]
AtHour = Annotated[int, Field(ge=0, le=23, description="Hour in the workspace time zone.")]


def _check_assignee(value: str | None) -> str | None:
    """`null`, `"owner"` or a user id (kept in its canonical lower-case form)."""
    if value is None or value == OWNER:
        return value
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise ValueError('assignee must be null, "owner" or a member id.') from exc


class _StepFields(BaseModel):
    title: StepTitle
    anchor: PlaybookAnchor
    offset_days: OffsetDays
    at_hour: AtHour = DEFAULT_AT_HOUR
    priority: TaskPriority = TaskPriority.NORMAL
    assignee: str | None = None
    checklist: Annotated[list[ChecklistLine], Field(max_length=MAX_CHECKLIST)] = Field(
        default_factory=list
    )

    @field_validator("assignee")
    @classmethod
    def _assignee(cls, value: str | None) -> str | None:
        return _check_assignee(value)


class PlaybookStepCreate(_StepFields, StrictModel):
    """A step in a new playbook: the server sets its id."""


class PlaybookStepWrite(_StepFields, StrictModel):
    """A step in an update: send the `id` to keep it, leave it out for a new step."""

    id: uuid.UUID | None = None


class PlaybookStepRead(_StepFields):
    id: uuid.UUID


class PlaybookCreate(StrictModel):
    name: PlaybookName
    description: PlaybookDescription | None = None
    applies_to: AppliesTo | None = None
    steps: Annotated[list[PlaybookStepCreate], Field(min_length=1, max_length=MAX_STEPS)]


class PlaybookUpdate(StrictModel):
    """PATCH: only the fields sent change; `steps` replaces the list (ids kept when sent)."""

    name: PlaybookName | None = None
    description: PlaybookDescription | None = None
    applies_to: AppliesTo | None = None
    steps: Annotated[list[PlaybookStepWrite] | None, Field(min_length=1, max_length=MAX_STEPS)] = (
        None
    )

    @field_validator("name", "steps")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("This can't be empty.")
        return value


class PlaybookRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    applies_to: str | None
    steps: list[PlaybookStepRead]
    version: int
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


PlaybookPage = Page[PlaybookRead]
