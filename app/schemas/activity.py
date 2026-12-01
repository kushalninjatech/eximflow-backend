"""Audit log, domain events and numbering series schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import ActorType, NumberingReset
from app.core.copy import FIELD_LABELS, HISTORY_FIELD_LABELS, event_line
from app.core.numbering import validate_template
from app.schemas.common import StrictModel


class FieldChangeRead(BaseModel):
    """One field's change in a history entry (W-06): old -> new, or masked for sensitive fields
    (bank details, message and comment text), whose values are never stored."""

    field: str
    label: str
    old: Any = None
    new: Any = None
    masked: bool = False


def field_label(field: str) -> str:
    """`address.<id>.city` -> "City"; canonical keys use their document field labels."""
    last = field.rsplit(".", 1)[-1]
    label = HISTORY_FIELD_LABELS.get(field) or FIELD_LABELS.get(field)
    label = label or HISTORY_FIELD_LABELS.get(last) or last.replace("_", " ")
    return label[:1].upper() + label[1:]


def field_changes(changes: dict[str, Any]) -> list[FieldChangeRead]:
    """Every module's audit `changes` in one shape: `{"f": {"from": a, "to": b}}` (or
    `{"f": {"changed": true}}` for masked fields; anything else is shown as the new value)."""
    out: list[FieldChangeRead] = []
    for key in sorted(changes):
        value = changes[key]
        if isinstance(value, dict) and value.get("changed") is True and "to" not in value:
            out.append(FieldChangeRead(field=key, label=field_label(key), masked=True))
        elif isinstance(value, dict) and ("from" in value or "to" in value):
            out.append(
                FieldChangeRead(
                    field=key, label=field_label(key), old=value.get("from"), new=value.get("to")
                )
            )
        else:
            out.append(FieldChangeRead(field=key, label=field_label(key), new=value))
    return out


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
    # `changes` as a list of field-level old -> new values with display labels.
    diffs: list[FieldChangeRead] = []

    @model_validator(mode="after")
    def _diffs(self) -> AuditEntryRead:
        if not self.diffs:
            self.diffs = field_changes(self.changes)
        return self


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
