"""Follow-ups API schemas (ADR 0054)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from app.core.approval_constants import ApprovalRoute
from app.core.compose_constants import (
    EscalationStep,
    FollowUpKind,
    FollowUpStatus,
    FollowUpStepOutcome,
    Tone,
)
from app.core.constants import Channel
from app.schemas.common import StrictModel
from app.schemas.pagination import Page


class FollowUpStepRead(BaseModel):
    step_no: int
    step: EscalationStep
    outcome: FollowUpStepOutcome
    tone: Tone | None
    channel: Channel | None
    contact_id: uuid.UUID | None
    language: str | None
    approval_id: uuid.UUID | None
    route: ApprovalRoute | None
    reasons: str | None
    deferred_until: datetime | None
    created_at: datetime


class FollowUpRead(BaseModel):
    id: uuid.UUID
    kind: FollowUpKind
    title: str
    item: str
    status: FollowUpStatus
    status_label: str
    shipment_id: uuid.UUID | None
    subject_type: str | None
    subject_id: uuid.UUID | None
    party_id: uuid.UUID | None
    party_name: str | None
    owner_user_id: uuid.UUID | None
    due_at: datetime | None
    steps_taken: int
    # What happens next and when (None once the ladder is done or the chase is closed).
    next_step: EscalationStep | None
    next_step_label: str | None
    next_due_at: datetime | None
    snoozed_until: datetime | None
    last_approval_id: uuid.UUID | None
    stop_reason: str | None
    resolved_at: datetime | None
    version: int
    created_at: datetime
    steps: list[FollowUpStepRead] = Field(default_factory=list)


class FollowUpPage(Page[FollowUpRead]):
    pass


class SnoozeRequest(StrictModel):
    until: AwareDatetime | None = None
    hours: Annotated[int, Field(ge=1, le=24 * 365)] | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.until is None) == (self.hours is None):
            raise ValueError("Give either `until` or `hours`.")
        return self


class StopRequest(StrictModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
