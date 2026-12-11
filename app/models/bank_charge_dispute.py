"""The bank's answer to a bank-charge dispute on one receipt (#876, ADR 0701 §"#876"): refunded
(an amount in the receipt's currency, at most its bank charges) or declined. Money at risk
resolves the receipt's `bank_overcharge` row `recovered` or `lost` from it.

One live answer per receipt; answers are immutable (archive one and record a new one).
`entity_id` is the receipt's (trigger `trg_bank_charge_disputes_entity`, ADR 0130)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.money_at_risk_constants import ChargeDisputeOutcome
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

REFUNDED_AMOUNT_MATCHES_OUTCOME = (
    "(outcome = 'refunded' AND refunded_amount IS NOT NULL AND refunded_amount > 0)"
    " OR (outcome = 'declined' AND refunded_amount IS NULL)"
)


class BankChargeDispute(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "bank_charge_disputes"
    __table_args__ = (
        Index(
            "uq_bank_charge_disputes_payment_live",
            "tenant_id",
            "payment_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        enum_check("outcome", ChargeDisputeOutcome),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(REFUNDED_AMOUNT_MATCHES_OUTCOME, name="refunded_amount_matches_outcome"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("payments_received.id", ondelete="RESTRICT"), index=True
    )
    outcome: Mapped[str] = mapped_column(String(16))
    # The receipt's currency (copied at insert); the refund is never converted.
    currency: Mapped[str] = mapped_column(String(3))
    refunded_amount: Mapped[Decimal | None] = mapped_column(default=None)
    # The date of the bank's refund credit or of its refusal.
    answered_on: Mapped[date] = mapped_column(Date)
    bank_reference: Mapped[str | None] = mapped_column(String(120), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
