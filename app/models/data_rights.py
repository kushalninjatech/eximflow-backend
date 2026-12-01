"""Tenant data rights (ADR 0068): workspace export archives and scheduled workspace deletion."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import DataRequestKind, DataRequestStatus
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class TenantDataRequest(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One export or deletion request. A deletion request outlives the purge as its record."""

    __tablename__ = "tenant_data_requests"
    __table_args__ = (
        enum_check("kind", DataRequestKind),
        enum_check("status", DataRequestStatus),
        CheckConstraint("kind = 'delete' OR scheduled_for IS NULL", name="schedule_only_delete"),
        CheckConstraint("sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        # At most one export in flight and one deletion pending per workspace.
        Index(
            "uq_tenant_data_requests_active_export",
            "tenant_id",
            unique=True,
            postgresql_where=text("kind = 'export' AND status IN ('queued', 'running')"),
        ),
        Index(
            "uq_tenant_data_requests_active_delete",
            "tenant_id",
            unique=True,
            postgresql_where=text("kind = 'delete' AND status IN ('scheduled', 'running')"),
        ),
    )

    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    scheduled_for: Mapped[datetime | None] = mapped_column(default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    # Export archive (tenant-scoped storage key) and when it is removed.
    storage_key: Mapped[str | None] = mapped_column(String(300), default=None)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, default=None)
    sha256: Mapped[str | None] = mapped_column(String(64), default=None)
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    # Counts only: tables, rows, documents, retained documents, retain_until. Never data.
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(String(200), default=None)
