"""One "template from a sample" run (#662, ADR 0712): the sample, the drafted template, what the
draft could not map and what was added by default, and the model's cost.

`ai_run_id` has no foreign key because `ai_runs` is partitioned. The run keeps labels and the
text the model reported as unmapped (at most 200 characters each), never the sample's values.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class TemplateSampleStatus(StrEnum):
    DRAFTED = "drafted"
    FAILED = "failed"


class TemplateSampleSourceMode(StrEnum):
    VISION = "vision"
    TEXT = "text"


class TemplateSampleRun(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "template_sample_runs"
    __table_args__ = (
        enum_check("status", TemplateSampleStatus),
        enum_check("source_mode", TemplateSampleSourceMode),
        CheckConstraint("locale ~ '^[a-z]{2}(-[A-Z]{2})?$'", name="locale_format"),
        CheckConstraint("jsonb_array_length(unmapped) <= 100", name="unmapped_max"),
        CheckConstraint("jsonb_array_length(added_items) <= 200", name="added_items_max"),
        CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="cost_non_negative"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        Index("ix_template_sample_runs_tenant_created", "tenant_id", "created_at"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    document_type_code: Mapped[str] = mapped_column(String(32), ForeignKey("document_types.code"))
    locale: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16))
    source_mode: Mapped[str] = mapped_column(String(8))
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_templates.id", ondelete="SET NULL"), default=None, index=True
    )
    unmapped: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Items the agreement check needed that the draft lacked, added with default labels (#662).
    added_items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    model: Mapped[str | None] = mapped_column(String(80), default=None)
    # Hard rule 5: the prompt version and the model's own confidence in the draft.
    prompt_version: Mapped[str | None] = mapped_column(String(50), default=None)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), default=None)
    error_code: Mapped[str | None] = mapped_column(String(40), default=None)
