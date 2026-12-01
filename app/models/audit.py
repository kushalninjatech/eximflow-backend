"""Append-only audit log and domain events. Both are range-partitioned by month (ADR 0006).

The primary key includes `created_at` because Postgres requires the partition key in every unique
constraint of a partitioned table.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import ActorType
from app.core.ids import new_id
from app.db.base import Base, TenantMixin, enum_check


class AuditLog(TenantMixin, Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        enum_check("actor_type", ActorType),
        Index("ix_audit_log_subject", "tenant_id", "subject_type", "subject_id"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(primary_key=True, server_default=func.now())
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    action: Mapped[str] = mapped_column(String(32))
    subject_type: Mapped[str] = mapped_column(String(64))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    summary: Mapped[str | None] = mapped_column(String(500), default=None)
    # Field-level before/after. Never message bodies or bank details.
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(128), default=None)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class DomainEvent(TenantMixin, Base):
    """What happened, for the activity feed, timelines and SSE fan-out."""

    __tablename__ = "domain_events"
    __table_args__ = (
        enum_check("actor_type", ActorType),
        Index("ix_domain_events_subject", "tenant_id", "subject_type", "subject_id"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(primary_key=True, server_default=func.now())
    type: Mapped[str] = mapped_column(String(80))
    subject_type: Mapped[str] = mapped_column(String(64))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
