"""Interactions: a logged call, meeting, visit or follow-up on any record (ENQ-05, INB-05)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.record_constants import InteractionDirection, InteractionKind
from app.core.subjects import SubjectType
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class Interaction(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    __tablename__ = "interactions"
    __table_args__ = (
        enum_check("subject_type", SubjectType),
        enum_check("kind", InteractionKind),
        enum_check("direction", InteractionDirection),
        CheckConstraint(
            "duration_minutes IS NULL OR (duration_minutes >= 0 AND duration_minutes <= 1440)",
            name="duration_range",
        ),
        Index("ix_interactions_subject", "tenant_id", "subject_type", "subject_id", "occurred_at"),
        # --- #319 interactions
        Index("ix_interactions_author", "tenant_id", "created_by", text("occurred_at DESC")),
    )

    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(String(16))
    direction: Mapped[str] = mapped_column(String(16), default=InteractionDirection.OUTBOUND)
    occurred_at: Mapped[datetime]
    duration_minutes: Mapped[int | None] = mapped_column(default=None)
    # Who we spoke to, from master data (optional).
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("contacts.id", ondelete="SET NULL"), default=None
    )
    summary: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(String(500), default=None)
    next_step: Mapped[str | None] = mapped_column(String(500), default=None)
    next_step_at: Mapped[datetime | None] = mapped_column(default=None)

    # --- #319 interactions: archive (soft) and the follow-up task made from `next_step_at`.
    archived_at: Mapped[datetime | None] = mapped_column(default=None)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), default=None
    )
