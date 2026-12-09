"""Government data file runs (ADR 0396): one row per file drafted for a portal or response file
read back. The drafted file itself is a `GOV_FILE` document linked to each record."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)
from app.packs.gov_files import GovFileDirection, GovFileRecordType


class GovFileRun(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "gov_file_runs"
    __table_args__ = (
        enum_check("direction", GovFileDirection),
        enum_check("record_type", GovFileRecordType),
        CheckConstraint(
            "row_count >= 0 AND applied_count >= 0 AND problem_count >= 0",
            name="counts_non_negative",
        ),
        Index("ix_gov_file_runs_recent", "tenant_id", text("created_at DESC"), "id"),
        Index("ix_gov_file_runs_kind", "tenant_id", "kind_code"),
    )

    kind_code: Mapped[str] = mapped_column(String(48))
    pack_code: Mapped[str] = mapped_column(String(16))
    direction: Mapped[str] = mapped_column(String(16))
    record_type: Mapped[str] = mapped_column(String(16))
    record_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()))
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    row_count: Mapped[int] = mapped_column(default=0)
    applied_count: Mapped[int] = mapped_column(default=0)
    problem_count: Mapped[int] = mapped_column(default=0)
    problems: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
