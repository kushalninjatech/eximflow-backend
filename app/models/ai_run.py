"""`ai_runs` (one ModelRouter run) and `llm_calls` (one provider call) — ADR 0015.

Both are tenant tables (RLS) and range-partitioned by month on `created_at` (ADR 0006), so the
primary key is `(id, created_at)` and `llm_calls.ai_run_id` is a plain indexed column, not a foreign
key (a foreign key to a partitioned table would need the parent's partition key too). The
recording service always writes the run before its calls.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Index, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus
from app.core.ids import new_id
from app.db.base import Base, TenantMixin

COST = Numeric(18, 8)


def _in(column: str, values: type[Any]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


class AIRun(TenantMixin, Base):
    __tablename__ = "ai_runs"
    __table_args__ = (
        CheckConstraint(_in("status", AIRunStatus), name="status"),
        Index("ix_ai_runs_task_created_at", "task", "created_at"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(primary_key=True)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(default=None)

    workflow: Mapped[str] = mapped_column(String(100))
    node: Mapped[str] = mapped_column(String(100))
    task: Mapped[str] = mapped_column(String(100))
    tier: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=AIRunStatus.RUNNING.value)
    reason: Mapped[str | None] = mapped_column(String(100), default=None)

    model: Mapped[str | None] = mapped_column(String(100), default=None)
    provider: Mapped[str | None] = mapped_column(String(50), default=None)
    prompt_id: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(50))
    prompt_hash: Mapped[str] = mapped_column(String(64))

    input_refs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)

    input_tokens: Mapped[int] = mapped_column(default=0)
    cached_input_tokens: Mapped[int] = mapped_column(default=0)
    cache_write_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal] = mapped_column(COST, default=Decimal(0))
    latency_ms: Mapped[int] = mapped_column(default=0)
    attempts: Mapped[int] = mapped_column(default=0)

    error: Mapped[str | None] = mapped_column(Text, default=None)
    trace_id: Mapped[str] = mapped_column(String(64))
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class LLMCall(TenantMixin, Base):
    __tablename__ = "llm_calls"
    __table_args__ = (
        CheckConstraint(_in("status", LLMCallStatus), name="status"),
        CheckConstraint(_in("purpose", LLMCallPurpose), name="purpose"),
        Index("ix_llm_calls_ai_run_id", "ai_run_id"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(primary_key=True)

    ai_run_id: Mapped[uuid.UUID]
    task: Mapped[str] = mapped_column(String(100))
    attempt: Mapped[int]
    purpose: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))

    model: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(50))
    prompt_id: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(50))

    input_tokens: Mapped[int] = mapped_column(default=0)
    cached_input_tokens: Mapped[int] = mapped_column(default=0)
    cache_write_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal] = mapped_column(COST, default=Decimal(0))
    latency_ms: Mapped[int] = mapped_column(default=0)

    provider_request_id: Mapped[str | None] = mapped_column(String(200), default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    trace_id: Mapped[str] = mapped_column(String(64))
