"""The shipping instructions draft: one per shipment, holding only what a person corrected on top
of master data (ADR 0353)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)


class ShippingInstructionDraft(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """`edits` holds the edited fields only (key = field name, value = the corrected value, null
    for a cleared field). The SI document records which `version` it was drafted from; the send
    records the message."""

    __tablename__ = "shipping_instruction_drafts"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(
            "drafted_version IS NULL OR drafted_version >= 1", name="drafted_version_positive"
        ),
    )

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), unique=True
    )
    edits: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    # Plain ids (documents are archived, never deleted): the constraint names a foreign key to
    # `generated_documents` would need are longer than Postgres allows.
    document_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    generated_document_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    doc_number: Mapped[str | None] = mapped_column(String(100), default=None)
    drafted_version: Mapped[int | None] = mapped_column(default=None)
    sent_message_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
