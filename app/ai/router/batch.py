"""Batch and transcribe inputs and outputs of `ModelRouter` (ADR 0013 amendment, AG1.5).

A batch is submitted now and collected later, often by another process: `BatchTicket` is the
JSON-serialisable receipt the caller stores (job row, task argument) between the two. It holds ids
only, never message content. One `ai_runs` row exists per item from submission on (status
`running`, `input_refs.mode = "batch"`); collecting finishes each row exactly once.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.clients.llm.base import LLMMessage
from app.core.ai_features import AIFeature
from app.core.constants import LLMCallPurpose, LLMCallStatus

# Our own cap per submission (providers allow 50,000-100,000): callers chunk larger work, so one
# provider outage or validation error never holds a whole night's work.
MAX_BATCH_ITEMS = 5_000

type BatchTicketStatus = Literal["submitted", "deferred", "needs_review"]


@dataclass(frozen=True, slots=True)
class BatchInput:
    """One item of a batch. `key` is the caller's id for it (unique in the batch); results come
    back under it. `input_refs` are ids/hashes of what the item reads, never content."""

    key: str
    messages: Sequence[LLMMessage]
    input_refs: Mapping[str, str] = field(default_factory=dict)
    shipment_id: uuid.UUID | None = None


class BatchAttempt(BaseModel):
    """A candidate the router skipped (status None) or a submission that failed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    provider: str
    purpose: LLMCallPurpose
    status: LLMCallStatus | None
    detail: str | None = None


class BatchTicketItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str
    custom_id: str
    run_id: uuid.UUID
    run_created_at: datetime
    trace_id: str
    # `llm_calls` rows already written under the run (failed submissions before this one).
    calls_before: int = Field(default=0, ge=0)
    redactions: dict[str, int] = Field(default_factory=dict)


class BatchTicket(BaseModel):
    """What `submit_batch` returns. `submitted`: collect it later with `collect_batch`.
    `deferred` / `needs_review`: nothing was sent; every item's run is already finished with
    that status and `reason`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    batch_ref: uuid.UUID
    task: str
    feature: AIFeature
    workflow: str
    node: str
    prompt_id: str
    prompt_version: str
    status: BatchTicketStatus
    submitted_at: datetime
    items: tuple[BatchTicketItem, ...]
    provider: str | None = None
    model: str | None = None
    purpose: LLMCallPurpose | None = None
    batch_id: str | None = None
    reason: str | None = None
    retry_after_s: float | None = None
    attempts: tuple[BatchAttempt, ...] = ()


@dataclass(frozen=True, slots=True)
class AudioInput:
    """Audio for a `transcribe` task. `duration_s` is the caller's measure (or an upper bound):
    the cost ceiling and the budget check use it before the call; the provider's billed
    duration is what gets recorded."""

    data: bytes
    media_type: str
    duration_s: Decimal
    language_hints: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.data:
            raise ValueError("audio is empty")
        if self.duration_s <= 0:
            raise ValueError("audio duration must be positive")
