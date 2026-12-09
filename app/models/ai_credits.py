"""AI credits (ADR 0702, migration 0704).

- `ai_credit_rates`: global reference data, the effective-dated rate card (credits per meter
  unit). The app role reads only; migrations and the ops script write.
- `ai_credit_accounts`: one per workspace "on credits" (no row = not metered). Its balance is the
  sum of its ledger; every change takes the row lock.
- `ai_credit_entries`: the append-only ledger (the app role may SELECT and INSERT only).
- `ai_credit_requests`: a workspace asking for more credits (#710 creates, #711 resolves).

Entries carry ids, meters, quantities, amounts and operator-typed reasons; never customer content.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ai_credits import CreditEntryKind, CreditRequestStatus
from app.core.ai_usage import Meter
from app.core.ids import new_id
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class AICreditRate(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "ai_credit_rates"
    __table_args__ = (
        enum_check("meter", Meter),
        CheckConstraint("credits_per_unit >= 0", name="credits_per_unit_not_negative"),
        UniqueConstraint("meter", "effective_from"),
    )

    meter: Mapped[str] = mapped_column(String(40))
    credits_per_unit: Mapped[Decimal]
    effective_from: Mapped[datetime]
    note: Mapped[str | None] = mapped_column(String(500), default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class AICreditAccount(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    __tablename__ = "ai_credit_accounts"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint("balance >= 0", name="balance_not_negative"),
        CheckConstraint("cycle_credited >= 0", name="cycle_credited_not_negative"),
    )

    balance: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # Start of the current grant cycle (a monthly grant starts a new one).
    cycle_started_at: Mapped[datetime]
    # Balance carried in at the cycle's start plus every positive entry since.
    cycle_credited: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # The low notice went out this cycle.
    low_notified_at: Mapped[datetime | None] = mapped_column(default=None)
    # The balance reached 0 (cleared when it goes above 0 again).
    exhausted_at: Mapped[datetime | None] = mapped_column(default=None)


class AICreditEntry(TenantMixin, Base):
    __tablename__ = "ai_credit_entries"
    __table_args__ = (
        enum_check("kind", CreditEntryKind),
        enum_check("meter", Meter, nullable=True),
        CheckConstraint(
            "(kind IN ('grant', 'top_up') AND amount > 0)"
            " OR (kind IN ('usage', 'expiry') AND amount <= 0)"
            " OR (kind = 'adjustment' AND amount <> 0)",
            name="amount_sign",
        ),
        CheckConstraint("balance_after >= 0", name="balance_after_not_negative"),
        CheckConstraint("unfunded >= 0", name="unfunded_not_negative"),
        UniqueConstraint("tenant_id", "source_key"),
        Index("ix_ai_credit_entries_tenant_created", "tenant_id", text("created_at DESC")),
        Index("ix_ai_credit_entries_tenant_kind_created", "tenant_id", "kind", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    kind: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal]
    balance_after: Mapped[Decimal]
    # Usage only: the credits the balance could not cover.
    unfunded: Mapped[Decimal] = mapped_column(default=Decimal(0))
    meter: Mapped[str | None] = mapped_column(String(40), default=None)
    quantity: Mapped[Decimal | None] = mapped_column(default=None)
    credits_per_unit: Mapped[Decimal | None] = mapped_column(default=None)
    feature: Mapped[str | None] = mapped_column(String(40), default=None)
    # `ai_usage_events` is partitioned (composite key), so no foreign key.
    usage_event_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    credit_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_credit_requests.id", ondelete="SET NULL"), default=None
    )
    source_key: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str | None] = mapped_column(String(500), default=None)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    actor_label: Mapped[str | None] = mapped_column(String(120), default=None)


class AICreditRequest(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    __tablename__ = "ai_credit_requests"
    __table_args__ = (
        enum_check("status", CreditRequestStatus),
        CheckConstraint(
            "granted_amount IS NULL OR granted_amount > 0", name="granted_amount_positive"
        ),
        UniqueConstraint("tenant_id", "reference"),
        Index(
            "uq_ai_credit_requests_open",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    reference: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(12), default=CreditRequestStatus.OPEN.value)
    reason: Mapped[str] = mapped_column(String(500))
    balance_at_request: Mapped[Decimal]
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    resolved_by_label: Mapped[str | None] = mapped_column(String(120), default=None)
    resolution_note: Mapped[str | None] = mapped_column(String(500), default=None)
    granted_amount: Mapped[Decimal | None] = mapped_column(default=None)
