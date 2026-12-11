"""Advances against orders (ADR 0121) and payments out (ADR 0122).

Money is NUMERIC(18,4) in the row's currency; FX rates NUMERIC(18,8). Both tables are tenant data
under forced RLS (migration 0062).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.money_constants import (
    AdvanceStatus,
    OutgoingPaymentKind,
    OutgoingPaymentMethod,
    OutgoingPaymentPurpose,
    OutgoingPaymentStatus,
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
from app.db.entities import EntityScopedMixin

Rate = Numeric(18, 8)


class OrderAdvance(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """Part of a receipt held for a sales order until a person applies it to the order's invoices
    (ADR 0121). Applications are `payment_allocations` rows with `advance_id` set; their sum in the
    advance's currency is `applied_amount`."""

    __tablename__ = "order_advances"
    __table_args__ = (
        enum_check("status", AdvanceStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("applied_amount >= 0 AND applied_amount <= amount", name="applied_range"),
        CheckConstraint(
            "(status = 'released' AND released_at IS NOT NULL AND applied_amount = 0)"
            " OR (status = 'held' AND released_at IS NULL AND applied_amount = 0)"
            " OR (status = 'partially_applied' AND released_at IS NULL"
            " AND applied_amount > 0 AND applied_amount < amount)"
            " OR (status = 'applied' AND released_at IS NULL AND applied_amount = amount)",
            name="status_matches_balance",
        ),
        CheckConstraint(
            "released_at IS NOT NULL OR release_reason IS NULL", name="release_reason_released"
        ),
        Index("ix_order_advances_order", "tenant_id", "sales_order_id", "status"),
        Index("ix_order_advances_customer", "tenant_id", "customer_id", "status"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("payments_received.id", ondelete="RESTRICT"), index=True
    )
    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT")
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    # The proforma invoice (advance request) this advance answers; it settles it (ADR 0121 §3).
    proforma_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), default=None, index=True
    )
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column()
    applied_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # The receipt's value date.
    received_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(24), default=AdvanceStatus.HELD)
    released_at: Mapped[datetime | None] = mapped_column(default=None)
    released_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    release_reason: Mapped[str | None] = mapped_column(String(500), default=None)


class OutgoingPayment(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    """Money paid out to a supplier or service provider, as the company's bank shows it. Recorded,
    never made by EximFlow (ADR 0122; hard rule 2)."""

    __tablename__ = "outgoing_payments"
    __table_args__ = (
        Index("uq_outgoing_payments_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("kind", OutgoingPaymentKind),
        enum_check("status", OutgoingPaymentStatus),
        enum_check("method", OutgoingPaymentMethod),
        # --- #260 commissions payable: a payment to a sales representative says so.
        enum_check("purpose", OutgoingPaymentPurpose, nullable=True),
        # --- end #260
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "converted_currency IS NULL OR converted_currency ~ '^[A-Z]{3}$'",
            name="converted_currency_format",
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "bank_charges IS NULL OR bank_charges >= 0", name="bank_charges_non_negative"
        ),
        CheckConstraint(
            "(converted_amount IS NULL) = (converted_currency IS NULL)"
            " AND (converted_amount IS NULL) = (fx_rate IS NULL)"
            " AND (converted_amount IS NULL) = (fx_rate_date IS NULL)",
            name="conversion_complete",
        ),
        CheckConstraint("fx_rate IS NULL OR fx_rate > 0", name="fx_rate_positive"),
        CheckConstraint(
            "converted_amount IS NULL OR converted_amount > 0", name="converted_amount_positive"
        ),
        CheckConstraint(
            "status <> 'cancelled' OR (cancel_reason IS NOT NULL AND cancelled_at IS NOT NULL)",
            name="cancel_reason",
        ),
        CheckConstraint("status <> 'recorded' OR recorded_at IS NOT NULL", name="recorded_at"),
        Index("ix_outgoing_payments_status", "tenant_id", "status", "payment_date"),
        Index("ix_outgoing_payments_vendor_bill", "tenant_id", "vendor_bill_id"),
    )

    ref: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), default=OutgoingPaymentKind.PAYMENT)
    status: Mapped[str] = mapped_column(String(16), default=OutgoingPaymentStatus.DRAFTED)
    payee_party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The supplier's bill (invoice) number; a link to supplier bills when they exist (P1).
    bill_reference: Mapped[str | None] = mapped_column(String(100), default=None)
    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    payment_date: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(16), default=OutgoingPaymentMethod.BANK_TRANSFER)
    bank_reference: Mapped[str | None] = mapped_column(String(120), default=None)
    # Our account it left from.
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("company_bank_accounts.id", ondelete="SET NULL"), default=None
    )
    # Our bank's charges for sending it, in `currency`.
    bank_charges: Mapped[Decimal | None] = mapped_column(default=None)
    # When the account debited another currency: what it debited, at which rate (per 1 unit).
    converted_amount: Mapped[Decimal | None] = mapped_column(default=None)
    converted_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    fx_rate: Mapped[Decimal | None] = mapped_column(Rate, default=None)
    fx_rate_date: Mapped[date | None] = mapped_column(Date, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    recorded_at: Mapped[datetime | None] = mapped_column(default=None)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(default=None)
    cancel_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # The supplier bill this payment pays (ADR 0372): recording it settles the bill, cancelling a
    # recorded one reverses that. Same payee and currency as the bill.
    vendor_bill_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("vendor_bills.id", ondelete="RESTRICT"), default=None
    )
    # --- #260 commissions payable: `commission` for a payment settling a representative's accruals.
    purpose: Mapped[str | None] = mapped_column(String(24), default=None)
    # --- end #260
