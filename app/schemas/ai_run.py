"""Records of AI work: one `ai_runs` row per router run, one `llm_calls` row per provider call."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus, RunMode, RunTier


class AIRunRef(BaseModel):
    """Primary key of a run: `ai_runs` is partitioned on `created_at`, so both are needed."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    created_at: datetime


class TokenTotals(BaseModel):
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: Decimal = Field(default=Decimal(0), ge=0)
    latency_ms: int = Field(default=0, ge=0)


class AIRunCreate(BaseModel):
    id: uuid.UUID
    created_at: datetime
    workflow: str = Field(max_length=100)
    node: str = Field(max_length=100)
    task: str = Field(max_length=100)
    tier: RunTier
    prompt_id: str
    prompt_version: str
    prompt_hash: str
    # References (ids, hashes, storage keys) of what the run read — never the content itself.
    input_refs: dict[str, str] = Field(default_factory=dict)
    trace_id: str
    shipment_id: uuid.UUID | None = None

    @property
    def ref(self) -> AIRunRef:
        return AIRunRef(id=self.id, created_at=self.created_at)


class AIRunFinish(TokenTotals):
    status: AIRunStatus
    finished_at: datetime
    reason: str | None = None
    model: str | None = None
    provider: str | None = None
    output: dict[str, Any] | None = None
    attempts: int = 0
    error: str | None = None


class LLMCallCreate(TokenTotals):
    ai_run_id: uuid.UUID
    created_at: datetime
    task: str
    attempt: int = Field(ge=1)
    purpose: LLMCallPurpose
    status: LLMCallStatus
    model: str
    provider: str
    prompt_id: str
    prompt_version: str
    provider_request_id: str | None = None
    error: str | None = None
    trace_id: str


class AIRunRead(TokenTotals):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    finished_at: datetime | None
    workflow: str
    node: str
    task: str
    tier: str
    status: AIRunStatus
    reason: str | None
    model: str | None
    provider: str | None
    prompt_id: str
    prompt_version: str
    prompt_hash: str
    input_refs: dict[str, Any]
    output: dict[str, Any] | None
    attempts: int
    error: str | None
    trace_id: str
    shipment_id: uuid.UUID | None

    @property
    def mode(self) -> RunMode:
        """`batch` or `transcribe` when the router recorded one, else `sync`."""
        return RunMode(str(self.input_refs.get("mode", RunMode.SYNC.value)))


class LLMCallRead(TokenTotals):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    ai_run_id: uuid.UUID
    task: str
    attempt: int
    purpose: LLMCallPurpose
    status: LLMCallStatus
    model: str
    provider: str
    prompt_id: str
    prompt_version: str
    provider_request_id: str | None
    error: str | None
    trace_id: str
