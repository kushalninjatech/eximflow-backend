"""Document reading runs, auto-accept thresholds per field type, and AI analysis of check
findings (ADRs 0046-0048). All tenant data under forced RLS (migration 0022)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.extraction_constants import (
    ExtractionStatus,
    ExtractionTrigger,
    TextMode,
    ThresholdMethod,
    TypeMethod,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class ExtractionRun(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One run of the ExtractionGraph over one document. `state` is the workflow's checkpoint
    after `current_step` (in-run resume, ADR 0046); it holds every field's signals."""

    __tablename__ = "extraction_runs"
    __table_args__ = (
        enum_check("status", ExtractionStatus),
        enum_check("trigger", ExtractionTrigger),
        enum_check("type_method", TypeMethod, nullable=True),
        enum_check("text_mode", TextMode, nullable=True),
        CheckConstraint(
            "type_confidence IS NULL OR (type_confidence >= 0 AND type_confidence <= 1)",
            name="type_confidence_range",
        ),
        CheckConstraint("attempts >= 0", name="attempts_positive"),
        Index("ix_extraction_runs_document", "tenant_id", "document_id", "created_at"),
        # At most one queued or running run per document.
        Index(
            "uq_extraction_runs_active",
            "document_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    trigger: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=ExtractionStatus.QUEUED)
    document_type_code: Mapped[str | None] = mapped_column(String(32), default=None)
    type_method: Mapped[str | None] = mapped_column(String(16), default=None)
    type_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    text_mode: Mapped[str | None] = mapped_column(String(16), default=None)
    current_step: Mapped[str | None] = mapped_column(String(40), default=None)
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    fields_written: Mapped[int] = mapped_column(Integer, default=0)
    auto_accepted: Mapped[int] = mapped_column(Integer, default=0)
    needs_review: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(18, 8), default=Decimal(0))
    ai_run_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), default=list)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(String(200), default=None)
    error: Mapped[str | None] = mapped_column(String(500), default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)


class ExtractionThreshold(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """Auto-accept threshold for one field type (a canonical field key) in one workspace.

    No row means every value of that field type needs review (the default until calibrated)."""

    __tablename__ = "extraction_thresholds"
    __table_args__ = (
        enum_check("method", ThresholdMethod),
        UniqueConstraint("tenant_id", "field_key"),
        CheckConstraint("threshold >= 0.5 AND threshold <= 1", name="threshold_range"),
        CheckConstraint(
            "calibrated_precision IS NULL OR (calibrated_precision >= 0 AND calibrated_precision <= 1)",
            name="precision_range",
        ),
        CheckConstraint(
            "coverage IS NULL OR (coverage >= 0 AND coverage <= 1)", name="coverage_range"
        ),
        CheckConstraint("support IS NULL OR support >= 0", name="support_positive"),
    )

    field_key: Mapped[str] = mapped_column(String(80), ForeignKey("canonical_fields.key"))
    threshold: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    method: Mapped[str] = mapped_column(String(16))
    calibrated_precision: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    coverage: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    support: Mapped[int | None] = mapped_column(Integer, default=None)
    calibrated_at: Mapped[datetime | None] = mapped_column(default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)


class DiscrepancyAIReview(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """ "AI analysis" of a name/address/description finding: whether the two printed values mean
    the same, and why. Advisory only: it never changes the finding (ADR 0047). Hard rule 5:
    confidence, model, prompt version, run and the quoted values are required."""

    __tablename__ = "discrepancy_ai_reviews"
    __table_args__ = (
        UniqueConstraint("discrepancy_id", "fingerprint"),
        CheckConstraint("kind IN ('name', 'address', 'description')", name="kind_valid"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        Index("ix_discrepancy_ai_reviews_run", "tenant_id", "check_run_id"),
    )

    discrepancy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("discrepancies.id", ondelete="CASCADE")
    )
    check_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("check_runs.id", ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    equivalent: Mapped[bool] = mapped_column(Boolean)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    explanation: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(64))
    ai_run_id: Mapped[uuid.UUID]
    quotes: Mapped[list[str]] = mapped_column(JSONB, default=list)
