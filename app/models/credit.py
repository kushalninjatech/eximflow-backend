"""Credit limits per party and the credit holds of sales orders confirmed over a limit
(PTY-11, SO-08; ADR 0132). Amounts are exact (NUMERIC(18,4)) with their ISO 4217 currency."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.masters_constants import CreditHoldReason, CreditHoldStatus, CreditLimitSource
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class PartyCreditLimit(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    """An internal or credit-insurer limit on a customer, valid for a period."""

    __tablename__ = "party_credit_limits"
    __table_args__ = (
        enum_check("source", CreditLimitSource),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name="validity_order",
        ),
        CheckConstraint(
            "source <> 'credit_insurer' OR insurer_name IS NOT NULL", name="insurer_named"
        ),
        Index("ix_party_credit_limits_party", "tenant_id", "party_id"),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    source: Mapped[str] = mapped_column(String(16))
    insurer_name: Mapped[str | None] = mapped_column(String(200), default=None)
    policy_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    conditions: Mapped[str | None] = mapped_column(Text, default=None)


class SalesOrderCreditHold(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A sales order asked to be confirmed over the customer's credit limit: it waits here for a
    person's decision. Amounts are in the workspace base currency (`currency`)."""

    __tablename__ = "sales_order_credit_holds"
    __table_args__ = (
        enum_check("status", CreditHoldStatus),
        enum_check("reason", CreditHoldReason),
        Index(
            "uq_sales_order_credit_holds_pending",
            "tenant_id",
            "sales_order_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        CheckConstraint(
            "status = 'pending' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="decided",
        ),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True
    )
    party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(16), default=CreditHoldStatus.PENDING)
    reason: Mapped[str] = mapped_column(String(24))
    currency: Mapped[str] = mapped_column(String(3))
    order_amount: Mapped[Decimal | None] = mapped_column(default=None)
    exposure_amount: Mapped[Decimal | None] = mapped_column(default=None)
    limit_amount: Mapped[Decimal | None] = mapped_column(default=None)
    over_by: Mapped[Decimal | None] = mapped_column(default=None)
    limit_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("party_credit_limits.id", ondelete="SET NULL"), default=None
    )
    # The exposure as computed when asked (and, once decided, when decided).
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    requested_at: Mapped[datetime] = mapped_column()
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_note: Mapped[str | None] = mapped_column(String(1000), default=None)
