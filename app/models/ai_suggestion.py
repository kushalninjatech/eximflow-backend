"""AI suggestions (#179, ADR 0080 amendment, ADR 0210 §6): what an AI twin proposes for one record,
kept as a suggestion until a person accepts or dismisses it.

There is no "clear" or "final" status: a screening hit or an export-control code is decided by a
person, never by AI. `subject_type` is validated in code (no CHECK: subject kinds grow by
migration elsewhere); `ai_run_id` has no foreign key because `ai_runs` is partitioned.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, Index, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class AISuggestionStatus(StrEnum):
    """Where a suggestion stands. None of these means "clear", "final" or "approved"."""

    OPEN = "open"  # waiting for a person
    ACCEPTED = "accepted"  # a person accepted it; the twin's applier wrote it to the record
    DISMISSED = "dismissed"  # a person dismissed it (optionally saying why)
    SUPERSEDED = "superseded"  # a newer suggestion for the same record and field replaced it


DECIDED = frozenset({AISuggestionStatus.ACCEPTED, AISuggestionStatus.DISMISSED})


class AISuggestion(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "ai_suggestions"
    __table_args__ = (
        enum_check("status", AISuggestionStatus),
        CheckConstraint(
            "jsonb_typeof(evidence) = 'array' AND jsonb_array_length(evidence) > 0",
            name="evidence_required",
        ),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint(
            "(status IN ('accepted', 'dismissed')) = (decided_at IS NOT NULL)", name="decided"
        ),
        Index("ix_ai_suggestions_subject", "tenant_id", "subject_type", "subject_id", "status"),
        Index("ix_ai_suggestions_tenant_created", "tenant_id", "created_at"),
    )

    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    # The record's field the suggestion is for (None: the record as a whole, e.g. a hit to explain).
    field: Mapped[str | None] = mapped_column(String(120), default=None)
    suggested_value: Mapped[Any] = mapped_column(JSONB)
    # What the suggestion was read from (document, page, quoted span, list entry...): never empty.
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # The AI job that made it (`screening_explain`, `export_control_suggest`...).
    job: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(
        String(16),
        default=AISuggestionStatus.OPEN.value,
        server_default=AISuggestionStatus.OPEN.value,
    )
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_reason: Mapped[str | None] = mapped_column(String(500), default=None)
