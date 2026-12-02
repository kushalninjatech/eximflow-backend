"""Excel/CSV imports of master data with AI column mapping (BUILD_PROMPT §13, ADR 0037, 0106)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.integration_constants import (
    ImportedSubject,
    ImportKind,
    ImportRowStatus,
    ImportStatus,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class Import(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "imports"
    __table_args__ = (enum_check("kind", ImportKind), enum_check("status", ImportStatus))

    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default=ImportStatus.MAPPING_PROPOSED)
    filename: Mapped[str] = mapped_column(String(300))
    file_key: Mapped[str] = mapped_column(String(300))
    file_sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int]
    row_count: Mapped[int]
    headers: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # [{"column", "header", "field", "confidence", "source", "ambiguous", "alternatives", ...}]
    proposal: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # {"<column index>": "<field>"} as confirmed by a person.
    mapping: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # {"created": n, "duplicate": n, "error": n, "skipped": n}
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)


class ImportRow(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    __tablename__ = "import_rows"
    __table_args__ = (
        UniqueConstraint("import_id", "row_number"),
        enum_check("status", ImportRowStatus),
    )

    import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imports.id", ondelete="CASCADE"), index=True
    )
    # 1-based spreadsheet row number (the header row is row 1), as the person sees it.
    row_number: Mapped[int]
    # As uploaded; never changed (a person's fixes go to `edits`).
    cells: Mapped[list[str | None]] = mapped_column(JSONB, default=list)
    # {"<field>": "<value>"}: what a person typed when fixing the row; overrides the mapped cell
    # ("" clears it). ADR 0106.
    edits: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default=ImportRowStatus.PENDING)
    # [{"field": "<field> | null", "code": "...", "message": "..."}]
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # The record created from this row, or the existing record it duplicates.
    entity_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # The record that one belongs to, for sub-records: a contact's party (ADR 0107).
    parent_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    duplicate_reason: Mapped[str | None] = mapped_column(String(200), default=None)


class ImportedRecord(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A record an open-balance import created (ADR 0112 §7): which import and which rows of it.
    A record is created by at most one import; never updated."""

    __tablename__ = "imported_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "subject_type", "subject_id"),
        enum_check("kind", ImportKind),
        enum_check("subject_type", ImportedSubject),
        Index("ix_imported_records_import", "import_id", "subject_type"),
    )

    import_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("imports.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(24))
    subject_type: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[uuid.UUID]
    # Spreadsheet rows (the header is row 1) the record was built from.
    row_numbers: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
