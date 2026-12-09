"""Presentations received under an import (applicant) LC (#350, ADR 0397 §9): one row per notice
from our bank that the supplier presented documents, the discrepancies the bank lists, our
decision, and the payable it leads to.

Separate from `bank_submissions` (presentations we make as beneficiary, ADR 0100): the two
lifecycles differ. Amounts are NUMERIC(18,4) in the LC's currency. Tenant data under forced RLS
(migration 0614); the row belongs to its LC's legal entity (ADR 0130).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.rules_constants import LCPresentationReceivedStatus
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


class LCPresentationReceived(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "lc_presentations_received"
    __table_args__ = (
        enum_check("status", LCPresentationReceivedStatus),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "status NOT IN ('refused', 'cancelled') OR decision_reason IS NOT NULL",
            name="reason_when_ended",
        ),
        CheckConstraint(
            "status NOT IN ('payable', 'paid') OR due_date IS NOT NULL", name="due_when_payable"
        ),
        CheckConstraint(
            "status NOT IN ('payable', 'paid') OR outgoing_payment_id IS NOT NULL",
            name="payment_when_payable",
        ),
        Index(
            "ix_lc_presentations_received_lc",
            "tenant_id",
            "letter_of_credit_id",
            "notified_on",
        ),
        Index(
            "uq_lc_presentations_received_reference",
            "tenant_id",
            "letter_of_credit_id",
            "reference",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        Index(
            "uq_lc_presentations_received_payment",
            "tenant_id",
            "outgoing_payment_id",
            unique=True,
            postgresql_where=text("outgoing_payment_id IS NOT NULL"),
        ),
    )

    letter_of_credit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="RESTRICT")
    )
    # The bank's bill reference for this presentation.
    reference: Mapped[str] = mapped_column(String(64))
    notified_on: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    # [{type, count}] and [{code, description}].
    documents: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    discrepancies: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # The bank's stated deadline for our waiver decision (never computed, UCP 600 art. 16(b)).
    decision_due_on: Mapped[date | None] = mapped_column(Date, default=None)
    status: Mapped[str] = mapped_column(String(16), default=LCPresentationReceivedStatus.RECEIVED)
    decision_reason: Mapped[str | None] = mapped_column(Text, default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", ondelete="RESTRICT"), default=None
    )
    due_date: Mapped[date | None] = mapped_column(Date, default=None)
    outgoing_payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("outgoing_payments.id", ondelete="RESTRICT"), default=None
    )
