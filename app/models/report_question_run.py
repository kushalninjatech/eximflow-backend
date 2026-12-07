"""One question asked of the reports (ADR 0456, #99 writes it).

`report_key` is the catalogue report that answers it (null when none does), validated in code (no
CHECK: reports are added by migration elsewhere). `query` holds `{filters, group_by, sort}`.
`ai_run_id` has no foreign key because `ai_runs` is partitioned.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ai_assist_constants import ReportQuestionStatus
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class ReportQuestionRun(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "report_question_runs"
    __table_args__ = (
        enum_check("status", ReportQuestionStatus),
        CheckConstraint("char_length(question) BETWEEN 1 AND 500", name="question_length"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        Index("ix_report_question_runs_tenant_created", "tenant_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    question: Mapped[str] = mapped_column(Text)
    report_key: Mapped[str | None] = mapped_column(String(40), default=None)
    query: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    explanation: Mapped[str | None] = mapped_column(Text, default=None)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(16))
