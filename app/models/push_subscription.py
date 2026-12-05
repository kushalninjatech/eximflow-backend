"""A member's browser or installed web app that can receive push notifications (ADR 0432)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.field_encryption import EncryptedColumns, register


class PushSubscription(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "push_subscriptions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "endpoint", name="uq_push_subscriptions_endpoint"),
        Index(
            "ix_push_subscriptions_user_active",
            "tenant_id",
            "user_id",
            postgresql_where=text("disabled_at IS NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # The push service's address for this browser: a capability, so it is only ever sent to by us.
    endpoint: Mapped[str] = mapped_column(Text)
    # The browser's public key and auth secret: encrypted at rest (ADR 0067), plaintext here.
    p256dh: Mapped[str] = mapped_column(Text)
    auth: Mapped[str] = mapped_column(Text)
    user_agent: Mapped[str | None] = mapped_column(String(300), default=None)
    last_success_at: Mapped[datetime | None] = mapped_column(default=None)
    failure_count: Mapped[int] = mapped_column(default=0)
    disabled_at: Mapped[datetime | None] = mapped_column(default=None)


def _always(_: Any, __: Connection) -> bool:
    return True


register(
    PushSubscription,
    EncryptedColumns("push_subscriptions", ("p256dh", "auth"), (), _always),
)
