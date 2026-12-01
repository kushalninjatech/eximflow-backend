"""Tasks: something a person (or an automation) has to do, on any record (ADR 0075).

`record_type`/`record_id` is the record the task lives on (its page shows it); the generic API
calls this pair the task's subject. `subject_type`/`subject_id` (older columns) say what inside
that record the task is about: the booking of a cut-off reminder, a follow-up, a document.
`shipment_id` stays for shipment tasks: the shipment coordinator (ADR 0002) writes them and
filters by it, so a task written with only `shipment_id` gets the shipment as its record.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.record_constants import TaskPriority
from app.core.shipment_constants import TaskAssigneeType, TaskSource, TaskStatus
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


def _record_type_default(context: Any) -> str | None:
    """A task inserted with only `shipment_id` (the coordinator's tasks) is on that shipment."""
    return "shipment" if context.get_current_parameters().get("shipment_id") else None


def _record_id_default(context: Any) -> uuid.UUID | None:
    value = context.get_current_parameters().get("shipment_id")
    return value if isinstance(value, uuid.UUID) else None


class Task(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "tasks"
    __table_args__ = (
        enum_check("status", TaskStatus),
        enum_check("assignee_type", TaskAssigneeType),
        enum_check("source", TaskSource),
        enum_check("priority", TaskPriority),
        CheckConstraint(
            "shipment_id IS NULL OR (record_type = 'shipment' AND record_id = shipment_id)",
            name="shipment_is_record",
        ),
        Index("ix_tasks_tenant_status_due", "tenant_id", "status", "due_at"),
        Index("ix_tasks_record", "tenant_id", "record_type", "record_id"),
        Index("ix_tasks_assignee", "tenant_id", "assignee_user_id", "status", "due_at"),
        # Tasks created by timers carry the timer's key, so a re-fired reminder adds nothing.
        Index(
            "uq_tasks_dedupe_key",
            "tenant_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
        ),
    )

    record_type: Mapped[str] = mapped_column(String(40), default=_record_type_default)
    record_id: Mapped[uuid.UUID] = mapped_column(default=_record_id_default)
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), default=None, index=True
    )
    # What the task is about inside its record: 'booking', 'document', 'follow_up' ...
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str | None] = mapped_column(Text, default=None)
    assignee_type: Mapped[str] = mapped_column(String(16), default=TaskAssigneeType.HUMAN)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), default=None)
    status: Mapped[str] = mapped_column(String(20), default=TaskStatus.OPEN)
    priority: Mapped[str] = mapped_column(
        String(8), default=TaskPriority.NORMAL, server_default=TaskPriority.NORMAL.value
    )
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    # When to remind the assignee (a timer, `task.reminder`); cleared once the task closes.
    remind_at: Mapped[datetime | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    source: Mapped[str] = mapped_column(String(16), default=TaskSource.MANUAL)
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)


class TaskChecklistItem(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One line of a task's checklist (TSK-02)."""

    __tablename__ = "task_checklist_items"
    __table_args__ = (Index("ix_task_checklist_items_task", "task_id", "position"),)

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(300))
    done: Mapped[bool] = mapped_column(default=False)
    done_at: Mapped[datetime | None] = mapped_column(default=None)
    done_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
