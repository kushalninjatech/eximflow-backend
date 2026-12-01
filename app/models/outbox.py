"""Outbox, timers and idempotency keys — the reliability plumbing (BUILD_PROMPT §3.3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import OutboxStatus, TimerStatus
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class OutboxItem(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Every external side effect, written in the same transaction as the state change (rule 4)."""

    __tablename__ = "outbox"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key"),
        enum_check("status", OutboxStatus),
        Index("ix_outbox_due", "status", "next_attempt_at"),
        # Contacts already written to (first-contact rule, ADR 0026); created in migration 0012.
        Index(
            "ix_outbox_recipient_contacts",
            text("((payload -> 'recipient'::text) -> 'contact_ids'::text)"),
            postgresql_using="gin",
            postgresql_where=text("status = 'sent'"),
        ),
    )

    kind: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default=OutboxStatus.PENDING)
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime]
    # Undo window: nothing is dispatched before this moment (BUILD_PROMPT §8.7).
    not_before: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), default=None)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    subject_type: Mapped[str | None] = mapped_column(String(64), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    sent_at: Mapped[datetime | None] = mapped_column(default=None)


class Timer(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Something to do at a time: cut-off reminders, follow-up checks, payment due dates."""

    __tablename__ = "timers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedupe_key"),
        enum_check("status", TimerStatus),
        Index("ix_timers_due", "status", "due_at"),
        Index("ix_timers_subject", "tenant_id", "subject_type", "subject_id"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )

    kind: Mapped[str] = mapped_column(String(64))
    subject_type: Mapped[str] = mapped_column(String(64))
    subject_id: Mapped[uuid.UUID]
    due_at: Mapped[datetime]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default=TimerStatus.PENDING)
    fired_at: Mapped[datetime | None] = mapped_column(default=None)
    # Scheduling the same reminder twice is a no-op when callers pass a dedupe key.
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)
    # Failed handler runs in a row; the timer is parked after `timer_max_attempts` (ADR 0042).
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(String(500), default=None)


class IdempotencyRecord(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """The stored result of a write sent with an `Idempotency-Key` header."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("tenant_id", "key"),)

    key: Mapped[str] = mapped_column(String(200))
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(500))
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int]
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expires_at: Mapped[datetime]
