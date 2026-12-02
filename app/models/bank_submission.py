"""Bills lodged with a bank (ADR 0100): under an LC, D/P, D/A or direct; the shipments and documents
they cover, the bank's discrepancies, acceptance and maturity."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.bank_constants import BankRoute, BankSubmissionStatus, DiscrepancyResolution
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


class BankSubmission(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "bank_submissions"
    __table_args__ = (
        enum_check("route", BankRoute),
        enum_check("status", BankSubmissionStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("tenor_days BETWEEN 0 AND 3650", name="tenor_range"),
        CheckConstraint("(route = 'lc') = (lc_id IS NOT NULL)", name="lc_route_has_lc"),
        CheckConstraint(
            "maturity_date IS NULL OR acceptance_date IS NULL OR maturity_date >= acceptance_date",
            name="maturity_after_acceptance",
        ),
        CheckConstraint(
            "(acceptance_date IS NULL) = (maturity_date IS NULL)", name="acceptance_has_maturity"
        ),
        CheckConstraint(
            "settled_amount IS NULL OR settled_amount >= 0", name="settled_not_negative"
        ),
        CheckConstraint(
            "status NOT IN ('refused', 'cancelled') OR status_reason IS NOT NULL",
            name="end_has_reason",
        ),
        Index("uq_bank_submissions_ref", "tenant_id", "ref", unique=True),
        Index("ix_bank_submissions_status", "tenant_id", "status", "maturity_date"),
    )

    ref: Mapped[str] = mapped_column(String(40))
    route: Mapped[str] = mapped_column(String(16))
    lc_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("letters_of_credit.id", ondelete="RESTRICT"), default=None, index=True
    )
    # The bank the documents are lodged with (a party with the `bank` role).
    bank_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    # Our account the proceeds go to.
    credit_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("company_bank_accounts.id", ondelete="RESTRICT"), default=None
    )
    # The issuing (LC) or collecting (D/P, D/A) bank, as the bank names it.
    counterparty_bank: Mapped[str | None] = mapped_column(Text, default=None)
    drawee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal]
    tenor_days: Mapped[int] = mapped_column(default=0)
    tenor_text: Mapped[str | None] = mapped_column(String(120), default=None)
    status: Mapped[str] = mapped_column(String(16), default=BankSubmissionStatus.DRAFT)
    status_since: Mapped[datetime]
    status_reason: Mapped[str | None] = mapped_column(Text, default=None)
    submitted_on: Mapped[date | None] = mapped_column(Date, default=None)
    # The bank's reference for the bill (in India the FBN/FBC number).
    bank_reference: Mapped[str | None] = mapped_column(String(64), default=None)
    forwarded_on: Mapped[date | None] = mapped_column(Date, default=None)
    acceptance_date: Mapped[date | None] = mapped_column(Date, default=None)
    maturity_date: Mapped[date | None] = mapped_column(Date, default=None)
    acceptance_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    settled_on: Mapped[date | None] = mapped_column(Date, default=None)
    settled_amount: Mapped[Decimal | None] = mapped_column(default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class BankSubmissionShipment(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "bank_submission_shipments"
    __table_args__ = (
        Index("uq_bank_submission_shipments", "submission_id", "shipment_id", unique=True),
    )

    submission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_submissions.id", ondelete="CASCADE")
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True
    )


class BankSubmissionDocument(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "bank_submission_documents"
    __table_args__ = (
        Index("uq_bank_submission_documents", "submission_id", "document_id", unique=True),
        CheckConstraint("originals IS NULL OR originals >= 0", name="originals_not_negative"),
        CheckConstraint("copies IS NULL OR copies >= 0", name="copies_not_negative"),
    )

    submission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_submissions.id", ondelete="CASCADE")
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int]
    originals: Mapped[int | None] = mapped_column(default=None)
    copies: Mapped[int | None] = mapped_column(default=None)


class BankDiscrepancy(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """A discrepancy the bank raised on a presentation, and how it was resolved (BNK-03)."""

    __tablename__ = "bank_discrepancies"
    __table_args__ = (
        enum_check("status", DiscrepancyResolution),
        CheckConstraint(
            "(status IN ('corrected', 'waived', 'refused')) = (resolved_on IS NOT NULL)",
            name="resolved_has_date",
        ),
        CheckConstraint("(fee_amount IS NULL) = (fee_currency IS NULL)", name="fee_has_currency"),
        CheckConstraint("fee_amount IS NULL OR fee_amount >= 0", name="fee_not_negative"),
        CheckConstraint(
            "fee_currency IS NULL OR fee_currency ~ '^[A-Z]{3}$'", name="fee_currency_iso"
        ),
    )

    submission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_submissions.id", ondelete="CASCADE"), index=True
    )
    raised_on: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text)
    document_type_code: Mapped[str | None] = mapped_column(String(32), default=None)
    status: Mapped[str] = mapped_column(String(16), default=DiscrepancyResolution.OPEN)
    resolution_note: Mapped[str | None] = mapped_column(Text, default=None)
    resolved_on: Mapped[date | None] = mapped_column(Date, default=None)
    fee_amount: Mapped[Decimal | None] = mapped_column(default=None)
    fee_currency: Mapped[str | None] = mapped_column(String(3), default=None)
