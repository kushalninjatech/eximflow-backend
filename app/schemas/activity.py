"""Audit log, domain events and numbering series schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import ActorType, NumberingReset
from app.core.copy import event_line
from app.core.numbering import validate_template
from app.schemas.common import StrictModel


class AuditEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    actor_type: ActorType
    actor_id: uuid.UUID | None
    action: str
    subject_type: str
    subject_id: uuid.UUID | None
    summary: str | None
    changes: dict[str, Any]
    ai_run_id: uuid.UUID | None


class EventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    type: str
    subject_type: str
    subject_id: uuid.UUID | None
    actor_type: ActorType
    actor_id: uuid.UUID | None
    payload: dict[str, Any]
    # The display line for the activity feed, from `app.core.copy` (never says "agent").
    line: str = ""

    @model_validator(mode="after")
    def _line(self) -> EventRead:
        if not self.line:
            self.line = event_line(self.type, self.payload)
        return self


class NumberingSeriesRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    template: str
    reset: NumberingReset
    period_label: str | None
    next_value: int
    version: int


class NumberingSeriesWrite(StrictModel):
    template: Annotated[str, Field(min_length=6, max_length=80)]
    reset: NumberingReset = NumberingReset.NEVER
    next_value: Annotated[int, Field(ge=1)] | None = None

    @field_validator("template")
    @classmethod
    def _has_sequence(cls, v: str) -> str:
        validate_template(v)
        return v


class NumberPreview(BaseModel):
    key: str
    next_number: str
