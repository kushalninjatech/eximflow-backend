"""What people see of AI runs (screens AI-13): one row per run, one run in detail, a page of runs.

Read-only views over `ai_runs` / `llm_calls` and the records that reference a run. Never the run's
`input_refs`, `output`, prompt text or a raw error body: those may hold untrusted content and PII.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class AIRunOutcome(StrEnum):
    """What came of a run, from a person's point of view."""

    WAITING = "waiting"
    APPROVED = "approved"
    EDITED = "edited"
    REJECTED = "rejected"
    UNDONE = "undone"
    EXPIRED = "expired"
    WROTE_DATA = "wrote_data"
    SHADOW = "shadow"
    FAILED = "failed"
    NEEDS_REVIEW = "needs_review"
    NO_ACTION = "no_action"


type AIRunMode = Literal["on", "shadow"]


class AIRunSubject(BaseModel):
    type: str
    id: uuid.UUID
    ref: str | None = Field(
        default=None, description="The record's human reference, if it has one."
    )


class AIRunSummaryRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    finished_at: datetime | None
    job: str = Field(description="The AI feature the run belongs to, or `<desk>_desk`.")
    job_label: str
    desk: str | None
    summary: str
    task: str
    tier: str
    status: str
    outcome: AIRunOutcome
    mode: AIRunMode
    model: str | None
    provider: str | None
    prompt_id: str
    prompt_version: str
    attempts: int
    subject: AIRunSubject | None
    approval_id: uuid.UUID | None
    desk_case_id: uuid.UUID | None
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_usd: str | None = Field(description="USD as a decimal string; null when costs are hidden.")
    latency_ms: int
    reason: str | None
    error: str | None = Field(description="A short code only, never a provider message.")


class LLMCallSummaryRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    attempt: int
    purpose: str
    status: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_usd: str | None
    latency_ms: int


class AIRunLinks(BaseModel):
    documents: list[uuid.UUID]
    audit_count: int
    approval_id: uuid.UUID | None
    desk_case_id: uuid.UUID | None


class AIRunDetailRead(AIRunSummaryRead):
    calls: list[LLMCallSummaryRead]
    links: AIRunLinks


class AIRunPage(BaseModel):
    items: list[AIRunSummaryRead]
    next_cursor: str | None
