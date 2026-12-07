"""One "Draft with AI" offer on an editor (ADR 0456, #94 writes it).

`kind` is the draft kind (`quotation`, `party`, …) and `subject_type` the record kind the draft
belongs to; both are validated in code (no CHECK: they grow by migration elsewhere). `ai_run_id`
has no foreign key because `ai_runs` is partitioned.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ai_assist_constants import AIDraftStatus
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class AIDraft(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "ai_drafts"
    __table_args__ = (
        enum_check("status", AIDraftStatus),
        CheckConstraint("(subject_type IS NULL) = (subject_id IS NULL)", name="subject_pair"),
        CheckConstraint(
            "fields_offered >= 0 AND (fields_kept IS NULL OR fields_kept >= 0) "
            "AND (fields_changed IS NULL OR fields_changed >= 0) "
            "AND COALESCE(fields_kept, 0) + COALESCE(fields_changed, 0) <= fields_offered",
            name="counts",
        ),
        CheckConstraint("(status = 'offered') = (decided_at IS NULL)", name="decided"),
        Index("ix_ai_drafts_tenant_created", "tenant_id", "created_at"),
        Index("ix_ai_drafts_kind", "tenant_id", "kind", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    kind: Mapped[str] = mapped_column(String(40))
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(
        String(16), default=AIDraftStatus.OFFERED, server_default=AIDraftStatus.OFFERED.value
    )
    fields_offered: Mapped[int] = mapped_column(default=0, server_default="0")
    fields_kept: Mapped[int | None] = mapped_column(default=None)
    fields_changed: Mapped[int | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
