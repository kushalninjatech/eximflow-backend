"""Commission accruals: what a sales representative has earned on an invoice (ADR 0411, #260).

One row is one earning event: an invoice finalised, a receipt allocated to it (pro rata), a fixed
amount per order, or the matching negative row when a credit note or a payment undo takes it back.
`(agreement_id, source_event, source_ref)` is unique, so a redelivered event never accrues twice.
An accrual is `accrued` until finance settles it: then it sits on a drafted payment out
(`in_settlement`) and becomes `settled` when that payment is recorded. Tenant data under forced RLS
(migration 0851).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import CHAR, CheckConstraint, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.money_constants import CommissionAccrualStatus
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)

COMMISSION_ACCRUAL_SUBJECT = "commission_accrual"


class CommissionAccrual(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    __tablename__ = "commission_accruals"
    __table_args__ = (
        enum_check("status", CommissionAccrualStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "(status IN ('in_settlement', 'settled')) = (outgoing_payment_id IS NOT NULL)",
            name="payment_when_settling",
        ),
        Index(
            "uq_commission_accruals_source",
            "agreement_id",
            "source_event",
            "source_ref",
            unique=True,
        ),
        Index("ix_commission_accruals_agent", "tenant_id", "agent_id", "status"),
        Index("ix_commission_accruals_order", "tenant_id", "sales_order_id"),
    )

    agreement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("commission_agreements.id", ondelete="RESTRICT"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="RESTRICT")
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True
    )
    source_event: Mapped[str] = mapped_column(String(64))
    source_ref: Mapped[uuid.UUID] = mapped_column(Uuid())
    # What the commission was worked out on (the invoice's FOB or invoice value share, or the
    # units' count for a per-unit amount), and the commission itself; negative when reversing.
    basis_amount: Mapped[Decimal] = mapped_column()
    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(CHAR(3))
    status: Mapped[str] = mapped_column(String(16), default=CommissionAccrualStatus.ACCRUED)
    outgoing_payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("outgoing_payments.id", ondelete="RESTRICT"), default=None, index=True
    )
