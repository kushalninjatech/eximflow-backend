"""Connected apps (Composio) and the replay log of signed webhooks (ADR 0035)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.integration_constants import (
    ConnectionHealth,
    ConnectionStatus,
    IntegrationProvider,
    WebhookEventStatus,
    WebhookSource,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class IntegrationConnection(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One connected mailbox or WhatsApp number. Holds Composio's connected-account id, never OAuth
    tokens (BUILD_PROMPT §12): Composio keeps the credentials."""

    __tablename__ = "integration_connections"
    __table_args__ = (
        enum_check("provider", IntegrationProvider),
        enum_check("status", ConnectionStatus),
        enum_check("health", ConnectionHealth),
        # A Composio account belongs to exactly one connection (webhooks resolve the tenant by it).
        Index(
            "uq_integration_connections_composio_account",
            "composio_account_id",
            unique=True,
            postgresql_where=text("composio_account_id IS NOT NULL"),
        ),
        Index("ix_integration_connections_provider", "tenant_id", "provider", "status"),
    )

    provider: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=ConnectionStatus.PENDING)
    health: Mapped[str] = mapped_column(String(16), default=ConnectionHealth.UNKNOWN)
    composio_account_id: Mapped[str | None] = mapped_column(String(100), default=None)
    composio_trigger_id: Mapped[str | None] = mapped_column(String(100), default=None)
    # Provider-side id some tools need (the WhatsApp Business phone_number_id).
    provider_account_ref: Mapped[str | None] = mapped_column(String(100), default=None)
    # The mailbox address or WhatsApp number, once known (display + own-domain screening).
    account_address: Mapped[str | None] = mapped_column(String(320), default=None)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(200)), default=list)
    connected_at: Mapped[datetime | None] = mapped_column(default=None)
    disconnected_at: Mapped[datetime | None] = mapped_column(default=None)
    last_sync_at: Mapped[datetime | None] = mapped_column(default=None)
    last_event_at: Mapped[datetime | None] = mapped_column(default=None)
    error_count: Mapped[int] = mapped_column(default=0)
    # Safe, short description of the last failure (never a provider response body).
    last_error: Mapped[str | None] = mapped_column(Text, default=None)


class WebhookEvent(UUIDPrimaryKeyMixin, Base):
    """Signed webhook deliveries already seen, for replay protection.

    Global (no tenant): a webhook is checked for replay before its tenant is known, and Clerk's
    organization events create tenants. It stores ids, hashes and status only, never payloads.
    """

    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("source", "event_id"),
        enum_check("source", WebhookSource),
        enum_check("status", WebhookEventStatus),
        Index("ix_webhook_events_received_at", "received_at"),
    )

    source: Mapped[str] = mapped_column(String(16))
    event_id: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str | None] = mapped_column(String(120), default=None)
    status: Mapped[str] = mapped_column(String(16), default=WebhookEventStatus.RECEIVED)
    body_sha256: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime]
    processed_at: Mapped[datetime | None] = mapped_column(default=None)
    attempts: Mapped[int] = mapped_column(default=1)
    error: Mapped[str | None] = mapped_column(String(500), default=None)
