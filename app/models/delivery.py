"""Durable sent-key record for outbound messages (ADR 0040).

The outbox dispatcher may hand the same item to the messaging adapter more than once (a worker
killed between "the provider accepted it" and "marked sent"). Composio's send tools take no
idempotency key, so the adapter claims the item's idempotency key here, in its own committed
transaction, *before* calling the provider, and records the provider's receipt after. A repeat
send finds the record and returns the first receipt (or refuses when the outcome is unknown)
instead of sending again.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import Channel, OutboundSendStatus
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class OutboundSend(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "outbound_sends"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key"),
        enum_check("status", OutboundSendStatus),
        enum_check("channel", Channel),
        CheckConstraint("attempts >= 1", name="attempts_positive"),
        CheckConstraint("status <> 'sent' OR sent_at IS NOT NULL", name="sent_has_time"),
    )

    # The outbox item's idempotency key: one record per message, however often it is retried.
    idempotency_key: Mapped[str] = mapped_column(String(200))
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=OutboundSendStatus.SENDING)
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="SET NULL"), default=None
    )
    provider: Mapped[str | None] = mapped_column(String(16), default=None)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), default=None)
    attempts: Mapped[int] = mapped_column(default=1)
    # When the current provider call started; a `sending` record older than the outbox lease
    # belongs to a worker that died mid-call.
    started_at: Mapped[datetime]
    sent_at: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(String(500), default=None)
