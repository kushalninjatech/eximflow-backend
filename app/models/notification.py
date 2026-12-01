"""Notifications for one member (SH-05) and each member's delivery preferences (SH-07)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.record_constants import NotificationKind
from app.db.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class Notification(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        enum_check("kind", NotificationKind),
        UniqueConstraint("tenant_id", "dedupe_key", name="uq_notifications_dedupe_key"),
        Index("ix_notifications_recipient", "tenant_id", "recipient_id", "created_at"),
        Index(
            "ix_notifications_unread",
            "tenant_id",
            "recipient_id",
            postgresql_where=text("read_at IS NULL AND in_app"),
        ),
    )

    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    # The record the notification opens (any subject kind, or None for workspace-wide ones).
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # Display text from app/core/copy.py, rendered when the notification was produced.
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(String(1000), default=None)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    source_event_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # One notification per (kind, source, recipient) however often the source is processed.
    dedupe_key: Mapped[str] = mapped_column(String(200))
    # Shown in the drawer (the member may have turned in-app off for this kind and kept email).
    in_app: Mapped[bool] = mapped_column(default=True)
    emailed: Mapped[bool] = mapped_column(default=False)
    read_at: Mapped[datetime | None] = mapped_column(default=None)


class NotificationPreference(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """Channels per notification kind and the daily digest, for one member of one workspace."""

    __tablename__ = "notification_preferences"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_notification_preferences_user"),
        CheckConstraint("digest_hour >= 0 AND digest_hour <= 23", name="digest_hour_range"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # {"<kind>": {"in_app": bool, "email": bool}}; kinds left out use the defaults.
    channels: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    daily_digest: Mapped[bool] = mapped_column(default=False)
    # Local hour (the member's time zone, else the workspace's) the digest goes out.
    digest_hour: Mapped[int] = mapped_column(default=8)
