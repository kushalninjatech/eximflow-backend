"""Cases (BM-168): a complaint or request from a buyer or supplier tracked to resolution,
its links to trade records, and the workspace's response targets. All three tables are tenant data
under forced RLS (migration 0531). The case is entity-scoped (ADR 0130): the `set_entity_id`
trigger fills the entity.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import CaseCategory, CasePriority, CaseSource, CaseStatus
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
from app.db.entities import EntityScopedMixin


class Case(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    EntityScopedMixin,
    Base,
):
    __tablename__ = "cases"
    __table_args__ = (
        Index("uq_cases_tenant_ref", "tenant_id", "ref", unique=True),
        # One case per conversation.
        Index(
            "uq_cases_message_thread",
            "message_thread_id",
            unique=True,
            postgresql_where=text("message_thread_id IS NOT NULL"),
        ),
        enum_check("category", CaseCategory),
        enum_check("priority", CasePriority),
        enum_check("source", CaseSource),
        enum_check("status", CaseStatus),
        CheckConstraint(
            "(source = 'inbox') = (message_thread_id IS NOT NULL)", name="inbox_has_thread"
        ),
        Index("ix_cases_status", "tenant_id", "status", "created_at"),
        Index("ix_cases_created", "tenant_id", "created_at", "id"),
        Index("ix_cases_owner", "tenant_id", "owner_id"),
        Index("ix_cases_due", "tenant_id", "due_at"),
    )

    # CASE-26-0001, from the `case` series at creation.
    ref: Mapped[str] = mapped_column(String(32))
    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    category: Mapped[str] = mapped_column(String(16))
    priority: Mapped[str] = mapped_column(String(8), default=CasePriority.NORMAL)
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), default=None
    )
    source: Mapped[str] = mapped_column(String(16), default=CaseSource.MANUAL)
    message_thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_threads.id", ondelete="RESTRICT"), index=True, default=None
    )
    status: Mapped[str] = mapped_column(String(24), default=CaseStatus.OPEN)
    resolution_note: Mapped[str | None] = mapped_column(Text, default=None)
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    closed_at: Mapped[datetime | None] = mapped_column(default=None)


class CaseLink(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """A record the case is about. `subject_id` is checked against the record's table by the
    service (the kinds are different tables, so there is no foreign key)."""

    __tablename__ = "case_links"
    __table_args__ = (
        UniqueConstraint("case_id", "subject_type", "subject_id", name="uq_case_links_target"),
        Index("ix_case_links_case", "tenant_id", "case_id"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="RESTRICT"))
    subject_type: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[uuid.UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class CaseSettings(TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    """The workspace's response targets: `{priority: hours}`. One row per workspace, created on
    first save; until then the defaults apply."""

    __tablename__ = "case_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    response_hours: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
