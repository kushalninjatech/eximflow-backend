"""Document sets (ADR 0357): documents of one shipment, ordered, with originals and copies,
merged into one stored PDF (`merged_document_id`) and sent as one message. Both tables are tenant
data under forced RLS (migration 0437)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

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
from app.schemas.document_set import DocumentSetPurpose, DocumentSetStatus


class DocumentSet(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "document_sets"
    __table_args__ = (
        enum_check("purpose", DocumentSetPurpose),
        enum_check("status", DocumentSetStatus),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_document_sets_shipment", "tenant_id", "shipment_id", "created_at", "id"),
    )

    name: Mapped[str] = mapped_column(String(120))
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    purpose: Mapped[str] = mapped_column(String(20))
    lc_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="SET NULL"), default=None, index=True
    )
    recipient_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default=DocumentSetStatus.DRAFT.value)
    # The last merged file. It stays set when the set changes afterwards (status back to draft),
    # so the history keeps pointing at what was merged.
    merged_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), default=None, index=True
    )
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # The approval of the last send (the person's send is the approval, ADR 0096).
    approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)


class DocumentSetItem(TenantMixin, Base):
    """One document in a set. `position` is 1-based and contiguous after every write."""

    __tablename__ = "document_set_items"
    __table_args__ = (
        UniqueConstraint("set_id", "position"),
        CheckConstraint("position >= 1", name="position_positive"),
        CheckConstraint("originals >= 0", name="originals_nonneg"),
        CheckConstraint("copies >= 0", name="copies_nonneg"),
    )

    set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_sets.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    originals: Mapped[int] = mapped_column(Integer, default=1)
    copies: Mapped[int] = mapped_column(Integer, default=0)
