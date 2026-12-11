"""Accounting sync with Zoho Books, Xero and QuickBooks Online (ADR 0395): the workspace's
connection, its mapping and the sync items (the push queue and the sync log).

`credentials_ref` (the OAuth token blob) is encrypted at rest with the field envelope (ADR 0067;
registered in `app.models`). Every table is tenant data under forced RLS.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.accounting_constants import (
    AccountingProviderKey,
    AccountingSyncStatus,
    ConnectionStatus,
    MappingKind,
    SyncAction,
    SyncRecordType,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class AccountingConnection(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """The workspace's books at one provider. At most one is not `disconnected` (one ledger)."""

    __tablename__ = "accounting_connections"
    __table_args__ = (
        enum_check("provider", AccountingProviderKey),
        enum_check("status", ConnectionStatus),
        Index("uq_accounting_connections_provider", "tenant_id", "provider", unique=True),
        Index(
            "uq_accounting_connections_active",
            "tenant_id",
            unique=True,
            postgresql_where=text("status <> 'disconnected'"),
        ),
        CheckConstraint(
            "(status = 'disconnected') = (disconnected_at IS NOT NULL)",
            name="disconnected_when_disconnected",
        ),
    )

    provider: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=ConnectionStatus.CONNECTED)
    external_org_id: Mapped[str | None] = mapped_column(String(100), default=None)
    external_org_name: Mapped[str | None] = mapped_column(String(200), default=None)
    # Encrypted token blob or a connected-account id; cleared on disconnect. Never logged.
    credentials_ref: Mapped[str | None] = mapped_column(Text, default=None)
    connected_at: Mapped[datetime]
    disconnected_at: Mapped[datetime | None] = mapped_column(default=None)


class AccountingMapping(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One EximFlow key (an account role, a tax treatment, an item, a bank account) mapped to a
    record in the provider's books."""

    __tablename__ = "accounting_mappings"
    __table_args__ = (
        enum_check("provider", AccountingProviderKey),
        enum_check("kind", MappingKind),
        Index(
            "uq_accounting_mappings_key",
            "tenant_id",
            "provider",
            "kind",
            "local_key",
            unique=True,
        ),
    )

    provider: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    local_key: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(100))
    external_name: Mapped[str | None] = mapped_column(String(200), default=None)


class AccountingSyncItem(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    """One thing to do in the books for one EximFlow record (ADR 0395)."""

    __tablename__ = "accounting_sync_items"
    __table_args__ = (
        enum_check("provider", AccountingProviderKey),
        enum_check("record_type", SyncRecordType),
        enum_check("action", SyncAction),
        enum_check("status", AccountingSyncStatus),
        Index("uq_accounting_sync_items_key", "idempotency_key", unique=True),
        Index("ix_accounting_sync_items_due", "tenant_id", "status", "next_attempt_at"),
        Index("ix_accounting_sync_items_record", "tenant_id", "record_type", "record_id"),
        CheckConstraint("attempts >= 0 AND record_version >= 1", name="counters_in_range"),
        CheckConstraint("(status = 'done') = (done_at IS NOT NULL)", name="done_at_when_done"),
    )

    provider: Mapped[str] = mapped_column(String(16))
    record_type: Mapped[str] = mapped_column(String(16))
    record_id: Mapped[uuid.UUID]
    action: Mapped[str] = mapped_column(String(8))
    record_version: Mapped[int] = mapped_column(default=1)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default=AccountingSyncStatus.PENDING)
    attempts: Mapped[int] = mapped_column(default=0)
    # The provider's id of what this item created (or voided).
    external_id: Mapped[str | None] = mapped_column(String(100), default=None)
    error_code: Mapped[str | None] = mapped_column(String(48), default=None)
    error_message: Mapped[str | None] = mapped_column(String(500), default=None)
    next_attempt_at: Mapped[datetime]
    done_at: Mapped[datetime | None] = mapped_column(default=None)
