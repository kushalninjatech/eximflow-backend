"""Tasks: something a person (or an automation) has to do, usually for a shipment."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.shipment_constants import TaskAssigneeType, TaskSource, TaskStatus
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class Task(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        enum_check("status", TaskStatus),
        enum_check("assignee_type", TaskAssigneeType),
        enum_check("source", TaskSource),
        Index("ix_tasks_tenant_status_due", "tenant_id", "status", "due_at"),
        # Tasks created by timers carry the timer's key, so a re-fired reminder adds nothing.
        Index(
            "uq_tasks_dedupe_key",
            "tenant_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
        ),
    )

    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), default=None, index=True
    )
    # What the task is about inside the shipment: 'booking', 'document', 'container' ...
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str | None] = mapped_column(Text, default=None)
    assignee_type: Mapped[str] = mapped_column(String(16), default=TaskAssigneeType.HUMAN)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
    status: Mapped[str] = mapped_column(String(20), default=TaskStatus.OPEN)
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    source: Mapped[str] = mapped_column(String(16), default=TaskSource.MANUAL)
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)
