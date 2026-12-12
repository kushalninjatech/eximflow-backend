"""Bank guarantees and standby LCs (#284): security a bank gave for us or in our favour, the
order, LC or customs record it secures, its expiry and claim period, and what happened to it
(reductions, claims, a release, an extension).

Amounts are NUMERIC(18,4). The guarantee's current amount is not stored: it is the amount less
what the reductions took off (the lowest reduction), computed by the service. Both tables are
tenant data under forced RLS (migration 0528); the guarantee belongs to a legal entity
(ADR 0130), its events follow it.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.money_constants import (
    ClaimResult,
    GuaranteeDirection,
    GuaranteeEventKind,
    GuaranteeInstrument,
    GuaranteePurpose,
    GuaranteeRules,
    GuaranteeStatus,
)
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
from app.db.entities import EntityScopedMixin


class BankGuarantee(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "bank_guarantees"
    __table_args__ = (
        enum_check("direction", GuaranteeDirection),
        enum_check("instrument", GuaranteeInstrument),
        enum_check("purpose", GuaranteePurpose),
        enum_check("rules", GuaranteeRules),
        enum_check("status", GuaranteeStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("expiry_date >= issue_date", name="expiry_not_before_issue"),
        CheckConstraint(
            "claim_period_end IS NULL OR claim_period_end >= issue_date",
            name="claim_period_not_before_issue",
        ),
        CheckConstraint(
            "num_nonnulls(sales_order_id, purchase_order_id, lc_id, customs_declaration_id) <= 1",
            name="one_linked_record",
        ),
        Index("ix_bank_guarantees_status", "tenant_id", "status", "expiry_date"),
        Index("ix_bank_guarantees_created", "tenant_id", "created_at", "id"),
    )

    direction: Mapped[str] = mapped_column(String(16))
    instrument: Mapped[str] = mapped_column(String(16))
    purpose: Mapped[str] = mapped_column(String(24))
    rules: Mapped[str] = mapped_column(String(16), default=GuaranteeRules.NONE.value)
    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    issue_date: Mapped[date] = mapped_column(Date)
    expiry_date: Mapped[date] = mapped_column(Date)
    claim_period_end: Mapped[date | None] = mapped_column(Date, default=None)
    applicant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    beneficiary_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    issuing_bank_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    our_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    bank_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT"), index=True, default=None
    )
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), index=True, default=None
    )
    lc_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="RESTRICT"), index=True, default=None
    )
    customs_declaration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customs_declarations.id", ondelete="RESTRICT"), index=True, default=None
    )
    status: Mapped[str] = mapped_column(String(16), default=GuaranteeStatus.DRAFT.value)
    status_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Commission and charges are informational notes in v1: nothing is accrued.
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class BankGuaranteeEvent(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """What happened to a guarantee: append-only."""

    __tablename__ = "bank_guarantee_events"
    __table_args__ = (
        enum_check("kind", GuaranteeEventKind),
        enum_check("result", ClaimResult, nullable=True),
        CheckConstraint("amount IS NULL OR amount > 0", name="amount_positive"),
        Index("ix_bank_guarantee_events_guarantee", "tenant_id", "guarantee_id", "created_at"),
    )

    guarantee_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_guarantees.id", ondelete="RESTRICT"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    on_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), default=None)
    result: Mapped[str | None] = mapped_column(String(16), default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
