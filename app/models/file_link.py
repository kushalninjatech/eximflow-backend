"""Files on any record (W-07): a document linked to a subject, with a label.

Documents keep their own `shipment_id` / `sales_order_id` / `purchase_order_id` columns (ADR 0040);
those count as links too (`GET /files` returns both). A link is archived, never deleted.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.subjects import SubjectType
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class FileLink(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, Base):
    __tablename__ = "file_links"
    __table_args__ = (
        enum_check("subject_type", SubjectType),
        Index("ix_file_links_subject", "tenant_id", "subject_type", "subject_id"),
        Index(
            "uq_file_links_live",
            "tenant_id",
            "document_id",
            "subject_type",
            "subject_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    label: Mapped[str | None] = mapped_column(String(120), default=None)
