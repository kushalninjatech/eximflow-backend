"""Onboarding progress (ONB-01..07, ADR 0119 §2)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.core.setup_constants import OnboardingMark, OnboardingState, OnboardingStep


class OnboardingMissing(BaseModel):
    """Something a step still needs before it counts as done."""

    code: str = Field(description="Stable key, e.g. `company.address`, `bank`.")
    message: str


class OnboardingStepRead(BaseModel):
    key: OnboardingStep
    label: str
    screen: str = Field(description="The onboarding screen of this step (ONB-xx).")
    state: OnboardingState = Field(
        description="`done` when the step's data exists, `skipped` when a person skipped it and "
        "it has no data yet, else `pending`."
    )
    required: bool = Field(description="Can't be skipped.")
    data_ready: bool = Field(description="The records this step asks for exist.")
    counts: dict[str, int] = Field(
        default_factory=dict, description="How many records the step found, e.g. registrations."
    )
    missing: list[OnboardingMissing] = Field(default_factory=list)
    mark: OnboardingMark | None = Field(
        default=None, description="What a person last recorded: completed or skipped."
    )
    marked_at: datetime | None = None
    marked_by: uuid.UUID | None = None


class OnboardingRead(BaseModel):
    steps: list[OnboardingStepRead]
    next_step: OnboardingStep | None = Field(
        description="The first step still pending (where the wizard resumes); none when finished."
    )
    done: int
    skipped: int
    total: int
    finished: bool = Field(description="Every step is done or skipped (ONB-07 shows the summary).")
