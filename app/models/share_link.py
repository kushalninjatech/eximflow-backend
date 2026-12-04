"""A read-only, expiring link to a shipment (or a set of its documents) for someone outside the
workspace (ADR 0391). Only the SHA-256 of the token is stored; the token itself is shown once."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CHAR, CheckConstraint, ForeignKey, Index, Integer, String, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.share_tokens import ShareSubjectType
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class ShareLink(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """Status is derived (`share_tokens.status_of`): revoked, pending approval, expired, active.
    `view_count` and `last_viewed_at` are written by the public page (#222)."""

    __tablename__ = "share_links"
    __table_args__ = (
        enum_check("subject_type", ShareSubjectType),
        CheckConstraint("view_count >= 0", name="view_count_not_negative"),
        Index("ix_share_links_tenant_shipment", "tenant_id", "shipment_id"),
    )

    # The public id inside the token; how the public page finds the link's workspace.
    key_id: Mapped[str] = mapped_column(String(32), unique=True)
    secret_hash: Mapped[str] = mapped_column(CHAR(64))
    token_hint: Mapped[str] = mapped_column(String(4))
    subject_type: Mapped[str] = mapped_column(String(16))
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    # The documents of a `document_set`; empty for a whole shipment.
    document_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), default=list, server_default=text("'{}'")
    )
    recipient_name: Mapped[str] = mapped_column(String(200))
    recipient_email: Mapped[str | None] = mapped_column(String(320), default=None)
    show_commercial: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    allow_download: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    note: Mapped[str | None] = mapped_column(String(1000), default=None)
    expires_at: Mapped[datetime]
    approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # False while an approval is pending.
    approved: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    last_viewed_at: Mapped[datetime | None] = mapped_column(default=None)
    view_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
