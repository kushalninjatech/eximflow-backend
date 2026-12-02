"""Custom roles, workspace API keys and outbound webhooks (ADR 0145-0147; migration 0075).

Every table is tenant-scoped with forced RLS. Permission and event-type lists are validated by the
application rather than CHECK constraints: both catalogues grow with every module, and a stored
value the code no longer knows is ignored (fails closed), never trusted.

Webhook signing secrets are encrypted at rest (ADR 0067, `app/db/field_encryption.py`). API-key
secrets are never stored: only the SHA-256 of the whole token.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.platform_constants import (
    ApiKeyOutcome,
    ApiKeyStatus,
    ApiScope,
    WebhookDisabledReason,
    WebhookStatus,
    WebhookTrigger,
)
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_array_check,
    enum_check,
)

# ---------------------------------------------------------------- custom roles (ADR 0145)


class CustomRole(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    """A named set of permissions plus hidden fields, assigned to members on top of their fixed
    role (`memberships.custom_role_id`)."""

    __tablename__ = "custom_roles"
    __table_args__ = (
        Index(
            "uq_custom_roles_name",
            "tenant_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
    )

    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(500), default=None)
    permissions: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    # [{"field_class": "cost", "resource": null | "quotation"}, ...]
    hidden_fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


# ---------------------------------------------------------------- API keys (ADR 0146)


class ApiKey(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    """`efk_<key_id>.<secret>`: acts for `member_id`, limited to `scopes`."""

    __tablename__ = "api_keys"
    __table_args__ = (
        # Global: a request finds its workspace from the key id before any tenant is known.
        Index("uq_api_keys_key_id", "key_id", unique=True),
        Index("ix_api_keys_member", "tenant_id", "member_id"),
        enum_check("status", ApiKeyStatus),
        enum_array_check("scopes", ApiScope),
        CheckConstraint("cardinality(scopes) > 0", name="scopes_not_empty"),
        CheckConstraint(
            "rate_limit_per_minute IS NULL OR rate_limit_per_minute > 0",
            name="rate_limit_positive",
        ),
        CheckConstraint("(status = 'revoked') = (revoked_at IS NOT NULL)", name="revoked_has_time"),
    )

    name: Mapped[str] = mapped_column(String(100))
    key_id: Mapped[str] = mapped_column(String(16))
    secret_hash: Mapped[str] = mapped_column(String(64))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memberships.id", ondelete="RESTRICT"))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    status: Mapped[str] = mapped_column(String(16), default=ApiKeyStatus.ACTIVE)
    # The key stops working at this time (an expiry chosen at creation, or the end of a
    # rotation's overlap).
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    rotated_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("api_keys.id", ondelete="SET NULL"), default=None
    )
    rotated_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)
    last_used_ip: Mapped[str | None] = mapped_column(String(64), default=None)
    # CIDR blocks; empty = any address.
    ip_allowlist: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    # Requests per minute; None = the deployment default.
    rate_limit_per_minute: Mapped[int | None] = mapped_column(default=None)


class ApiKeyRequest(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Audit of key use: one row per request made with a key (allowed or refused after the key
    itself was recognised). Kept for `API_KEY_LOG_RETENTION_DAYS`."""

    __tablename__ = "api_key_requests"
    __table_args__ = (
        Index("ix_api_key_requests_key", "tenant_id", "api_key_id", "created_at"),
        Index("ix_api_key_requests_created", "created_at"),
        enum_check("outcome", ApiKeyOutcome),
    )

    api_key_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("api_keys.id", ondelete="CASCADE"))
    created_at: Mapped[datetime]
    method: Mapped[str] = mapped_column(String(8))
    # The operation (endpoint function name, ADR 0065) and the concrete path.
    operation: Mapped[str | None] = mapped_column(String(80), default=None)
    path: Mapped[str] = mapped_column(String(500))
    ip: Mapped[str | None] = mapped_column(String(64), default=None)
    request_id: Mapped[str | None] = mapped_column(String(64), default=None)
    outcome: Mapped[str] = mapped_column(String(24))


# ---------------------------------------------------------------- webhooks (ADR 0147)


class WebhookSubscription(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    """Where to send which events, signed with `secret`, seen through a role's field policy."""

    __tablename__ = "webhook_subscriptions"
    __table_args__ = (
        Index("ix_webhook_subscriptions_live", "tenant_id", "status"),
        enum_check("status", WebhookStatus),
        enum_check("disabled_reason", WebhookDisabledReason, nullable=True),
        CheckConstraint("(role IS NULL) <> (custom_role_id IS NULL)", name="one_role"),
        CheckConstraint("role IS NULL OR role <> 'owner'", name="role_not_owner"),
        CheckConstraint("consecutive_failures >= 0", name="failures_not_negative"),
    )

    url: Mapped[str] = mapped_column(String(2000))
    description: Mapped[str | None] = mapped_column(String(300), default=None)
    event_types: Mapped[list[str]] = mapped_column(ARRAY(String(60)))
    # Payloads are filtered through this role's permissions and hidden fields.
    role: Mapped[str | None] = mapped_column(String(16), default=None)
    custom_role_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("custom_roles.id", ondelete="RESTRICT"), default=None
    )
    # Encrypted at rest (ADR 0067). The previous secret keeps signing during a rotation overlap.
    secret: Mapped[str] = mapped_column(Text)
    previous_secret: Mapped[str | None] = mapped_column(Text, default=None)
    previous_secret_expires_at: Mapped[datetime | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(16), default=WebhookStatus.ACTIVE)
    disabled_reason: Mapped[str | None] = mapped_column(String(16), default=None)
    disabled_at: Mapped[datetime | None] = mapped_column(default=None)
    consecutive_failures: Mapped[int] = mapped_column(default=0)
    failing_since: Mapped[datetime | None] = mapped_column(default=None)
    last_success_at: Mapped[datetime | None] = mapped_column(default=None)
    last_failure_at: Mapped[datetime | None] = mapped_column(default=None)


class WebhookDelivery(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One event for one subscription (a redelivery is a new row with the same `event_id`). Its
    status comes from the outbox item that carries it."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        Index(
            "uq_webhook_deliveries_event",
            "tenant_id",
            "subscription_id",
            "event_id",
            unique=True,
            postgresql_where=text("source = 'event'"),
        ),
        Index("ix_webhook_deliveries_subscription", "tenant_id", "subscription_id", "created_at"),
        Index("ix_webhook_deliveries_created", "created_at"),
        enum_check("source", WebhookTrigger),
    )

    subscription_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("webhook_subscriptions.id", ondelete="CASCADE")
    )
    # The `webhook-id` header: the same for every attempt and every redelivery of an event.
    event_id: Mapped[uuid.UUID]
    event_type: Mapped[str] = mapped_column(String(60))
    source: Mapped[str] = mapped_column(String(16), default=WebhookTrigger.EVENT)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    outbox_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("outbox.id", ondelete="SET NULL"), default=None
    )
    redelivery_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("webhook_deliveries.id", ondelete="SET NULL"), default=None
    )
    requested_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    attempts: Mapped[int] = mapped_column(default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(default=None)
    last_status_code: Mapped[int | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(String(300), default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(default=None)


class WebhookDeliveryAttempt(UUIDPrimaryKeyMixin, TenantMixin, Base):
    __tablename__ = "webhook_delivery_attempts"
    __table_args__ = (
        Index("ix_webhook_delivery_attempts_delivery", "tenant_id", "delivery_id", "attempt_no"),
    )

    delivery_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("webhook_deliveries.id", ondelete="CASCADE")
    )
    attempt_no: Mapped[int]
    created_at: Mapped[datetime]
    succeeded: Mapped[bool]
    status_code: Mapped[int | None] = mapped_column(default=None)
    duration_ms: Mapped[int | None] = mapped_column(default=None)
    error: Mapped[str | None] = mapped_column(String(300), default=None)
    response_excerpt: Mapped[str | None] = mapped_column(String(500), default=None)
