"""Smart inbox analysis, promises made in messages, and the Orders "AI analysis" (ADR 0049-0051).

- `message_analyses`: one row per analysed inbound message: the Inbox card (summary, intent with
  evidence, facts, risk flags this pass added, link candidates and decision, suggested actions as
  approval ids). Unique per message, so a re-delivered intake task never analyses twice.
- `commitments`: "will send the BL draft by 6 pm" with its due time; a timer checks it.
- `requirement_analyses`: the latest analysis of a requirement (RFQ): per-field status with
  evidence, catalogue matches, required documents from the rule packs, credit and term deviations,
  and the drafts it proposed.

Model output stored here always carries its evidence, confidence, model and prompt version
(hard rule 5). No message text is stored beyond short verbatim evidence quotes.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.integration_constants import RiskFlag
from app.core.intake_constants import (
    AnalysisStatus,
    CommitmentStatus,
    IntakeIntent,
    LinkDecision,
    LinkTargetType,
    RequirementAnalysisStatus,
)
from app.db.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_array_check,
    enum_check,
)


class MessageAnalysis(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "message_analyses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "message_id", name="uq_message_analyses_message"),
        enum_check("status", AnalysisStatus),
        enum_check("intent", IntakeIntent, nullable=True),
        enum_check("link_decision", LinkDecision, nullable=True),
        enum_check("linked_target_type", LinkTargetType, nullable=True),
        enum_array_check("risk_flags", RiskFlag),
        Index("ix_message_analyses_thread", "thread_id", "created_at"),
    )

    # No foreign key into the partitioned `messages` (ADR 0015 §3).
    message_id: Mapped[uuid.UUID]
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("message_threads.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(64), default=None)
    attempts: Mapped[int] = mapped_column(default=1)
    language: Mapped[str | None] = mapped_column(String(16), default=None)
    translated: Mapped[bool] = mapped_column(default=False)
    # English rendering in object storage, next to the original body (the original is kept).
    translation_key: Mapped[str | None] = mapped_column(String(300), default=None)
    intent: Mapped[str | None] = mapped_column(String(32), default=None)
    secondary_intents: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    # [{"quote", "found"}]: `found` is the deterministic verbatim check.
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    summary: Mapped[str | None] = mapped_column(String(300), default=None)
    # [{"kind", "label", "value", "evidence", "found"}]
    facts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    urgency: Mapped[str | None] = mapped_column(String(16), default=None)
    # Flags this pass added (the ingest screen's flags live on the thread).
    risk_flags: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    risk_details: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    link_decision: Mapped[str | None] = mapped_column(String(24), default=None)
    # Ranked: [{"target_type", "target_id", "label", "score", "signals", "matched_refs"}]
    link_candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    linked_target_type: Mapped[str | None] = mapped_column(String(16), default=None)
    linked_target_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # [{"kind", "label", "approval_id", "status"}]: every action is an approval, never a send.
    suggested_actions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # [{"attachment_id", "filename", "document_id", "status"}]
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    commitment_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # {"node": "ai_run_id"}
    ai_runs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    model: Mapped[str | None] = mapped_column(String(64), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(16), default=None)


class Commitment(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "commitments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "message_id", name="uq_commitments_message"),
        enum_check("status", CommitmentStatus),
        Index("ix_commitments_thread_status", "tenant_id", "thread_id", "status"),
    )

    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("message_threads.id", ondelete="CASCADE")
    )
    message_id: Mapped[uuid.UUID]
    party_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    promise: Mapped[str] = mapped_column(String(200))
    due_text: Mapped[str | None] = mapped_column(String(100), default=None)
    due_at: Mapped[datetime]
    check_at: Mapped[datetime]
    # "text" (deterministic parse) or "reader" (the model's suggestion).
    due_source: Mapped[str] = mapped_column(String(16))
    involves_document: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(24), default=CommitmentStatus.OPEN)
    evidence: Mapped[str | None] = mapped_column(String(300), default=None)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    model: Mapped[str | None] = mapped_column(String(64), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(16), default=None)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    resolved_by_message_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class RequirementAnalysis(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "requirement_analyses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "requirement_id", name="uq_requirement_analyses_requirement"),
        enum_check("status", RequirementAnalysisStatus),
    )

    requirement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("requirements.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(64), default=None)
    runs: Mapped[int] = mapped_column(default=1)
    analysed_at: Mapped[datetime]
    # {field: {status, value, confidence, evidence[]}}
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    gaps: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    product_matches: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    required_documents: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    compliance_notes: Mapped[list[str]] = mapped_column(ARRAY(String(300)), default=list)
    credit: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    term_deviations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    clarifying_question: Mapped[str | None] = mapped_column(String(2000), default=None)
    clarifying_approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    quotation_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    quotation_approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    notes: Mapped[list[str]] = mapped_column(ARRAY(String(300)), default=list)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    model: Mapped[str | None] = mapped_column(String(64), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(16), default=None)
