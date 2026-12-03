"""Forward contracts (ADR 0373): what finance booked with its bank to lock a rate, with the
utilisations against receipts and the rollovers recorded on it. Record only: EximFlow never books,
cancels or settles anything with a bank (hard rule 2).

Amounts are NUMERIC(18,4) in the base currency (the currency sold forward); rates NUMERIC(18,6)
are quote per 1 base; gains and losses NUMERIC(18,4) in the quote currency. All three tables are
tenant data under forced RLS (migration 0461).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.fx_constants import FxContractStatus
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

Rate6 = Numeric(18, 6)


class FxContract(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    """A forward contract: `amount` of `base` sold to `bank_name` for `quote` at `rate`."""

    __tablename__ = "fx_contracts"
    __table_args__ = (
        Index("uq_fx_contracts_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("status", FxContractStatus),
        CheckConstraint("base ~ '^[A-Z]{3}$'", name="base_format"),
        CheckConstraint("quote ~ '^[A-Z]{3}$'", name="quote_format"),
        CheckConstraint("base <> quote", name="base_not_quote"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("rate > 0", name="rate_positive"),
        CheckConstraint("maturity_date >= booked_on", name="maturity_after_booking"),
        CheckConstraint(
            "utilised_amount >= 0 AND utilised_amount <= amount", name="utilised_range"
        ),
        CheckConstraint("balance_amount >= 0 AND balance_amount <= amount", name="balance_range"),
        CheckConstraint(
            "cancel_spot_rate IS NULL OR cancel_spot_rate > 0", name="cancel_spot_rate_positive"
        ),
        CheckConstraint(
            "status <> 'cancelled' OR (cancelled_on IS NOT NULL AND cancel_reason IS NOT NULL"
            " AND cancel_spot_rate IS NOT NULL)",
            name="cancel_complete",
        ),
        Index("ix_fx_contracts_status", "tenant_id", "status", "maturity_date"),
        Index("ix_fx_contracts_booked", "tenant_id", "booked_on", "created_at"),
    )

    # FWD/26-27/0001, from the `fx_contract` series at creation.
    ref: Mapped[str] = mapped_column(String(32))
    bank_name: Mapped[str] = mapped_column(String(200))
    bank_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The bank's deal number.
    bank_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    # Sold forward (the receivable's currency) and bought (usually the workspace base currency).
    base: Mapped[str] = mapped_column(String(3))
    quote: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column()
    rate: Mapped[Decimal] = mapped_column(Rate6)
    booked_on: Mapped[date] = mapped_column(Date)
    maturity_date: Mapped[date] = mapped_column(Date)
    utilised_amount: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    balance_amount: Mapped[Decimal] = mapped_column()
    status: Mapped[str] = mapped_column(String(16), default=FxContractStatus.BOOKED)
    cancelled_on: Mapped[date | None] = mapped_column(Date, default=None)
    cancel_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    cancel_spot_rate: Mapped[Decimal | None] = mapped_column(Rate6, default=None)
    # In the quote currency; positive is a gain (utilisations + cancellation).
    gain_loss: Mapped[Decimal] = mapped_column(default=Decimal(0), server_default=text("0"))
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class FxContractUtilisation(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Part of a contract delivered against a receipt (written by the utilisation ticket)."""

    __tablename__ = "fx_contract_utilisations"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("spot_rate > 0", name="spot_rate_positive"),
        Index("ix_fx_contract_utilisations_contract", "tenant_id", "fx_contract_id", "utilised_on"),
    )

    fx_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("fx_contracts.id", ondelete="RESTRICT")
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payments_received.id", ondelete="RESTRICT"), default=None, index=True
    )
    reference: Mapped[str | None] = mapped_column(String(64), default=None)
    amount: Mapped[Decimal] = mapped_column()
    utilised_on: Mapped[date] = mapped_column(Date)
    spot_rate: Mapped[Decimal] = mapped_column(Rate6)
    gain_loss: Mapped[Decimal] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class FxContractRollover(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """A contract's maturity moved to a later date at a new rate (written by the rollover
    ticket)."""

    __tablename__ = "fx_contract_rollovers"
    __table_args__ = (
        CheckConstraint("to_maturity > from_maturity", name="later_maturity"),
        CheckConstraint("from_rate > 0 AND to_rate > 0", name="rates_positive"),
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_fx_contract_rollovers_contract", "tenant_id", "fx_contract_id", "rolled_on"),
    )

    fx_contract_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("fx_contracts.id", ondelete="RESTRICT")
    )
    from_maturity: Mapped[date] = mapped_column(Date)
    to_maturity: Mapped[date] = mapped_column(Date)
    from_rate: Mapped[Decimal] = mapped_column(Rate6)
    to_rate: Mapped[Decimal] = mapped_column(Rate6)
    rolled_on: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
