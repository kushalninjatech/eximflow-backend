"""Trade-finance facilities (ADR 0391, BNK-05): a limit a bank sanctioned (pre-shipment credit,
bill discounting, overdraft...), the drawdowns made against it and their repayment.

Amounts are NUMERIC(18,4). A drawdown always has the facility's currency (a CHECK-free rule the
service enforces: FX-linked lines are out of scope). Both tables are tenant data under forced RLS
(migration 0524); the facility belongs to a legal entity (ADR 0130), its drawdowns follow it.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.money_constants import DrawdownStatus, FacilityKind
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


class BankFacility(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "bank_facilities"
    __table_args__ = (
        enum_check("kind", FacilityKind),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        CheckConstraint("limit_amount > 0", name="limit_positive"),
        CheckConstraint("tenor_days IS NULL OR tenor_days > 0", name="tenor_positive"),
        CheckConstraint(
            "interest_rate_pct IS NULL OR (interest_rate_pct >= 0 AND interest_rate_pct <= 100)",
            name="rate_range",
        ),
        Index("ix_bank_facilities_bank", "tenant_id", "bank_id", "created_at"),
        Index("ix_bank_facilities_kind", "tenant_id", "kind", "created_at"),
    )

    bank_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parties.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(24))
    name: Mapped[str] = mapped_column(String(120))
    currency: Mapped[str] = mapped_column(String(3))
    limit_amount: Mapped[Decimal] = mapped_column()
    tenor_days: Mapped[int | None] = mapped_column(Integer, default=None)
    interest_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 4), default=None)
    sanctioned_on: Mapped[date | None] = mapped_column(Date, default=None)
    review_on: Mapped[date | None] = mapped_column(Date, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class FacilityDrawdown(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "facility_drawdowns"
    __table_args__ = (
        enum_check("status", DrawdownStatus),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("due_on IS NULL OR due_on >= drawn_on", name="due_not_before_drawn"),
        CheckConstraint("repaid_on IS NULL OR repaid_on >= drawn_on", name="repaid_not_before"),
        CheckConstraint("(status = 'repaid') = (repaid_on IS NOT NULL)", name="repaid_has_date"),
        Index("ix_facility_drawdowns_facility", "tenant_id", "facility_id", "drawn_on", "id"),
        Index("ix_facility_drawdowns_due", "tenant_id", "status", "due_on"),
    )

    facility_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bank_facilities.id", ondelete="RESTRICT"), index=True
    )
    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    drawn_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date | None] = mapped_column(Date, default=None)
    repaid_on: Mapped[date | None] = mapped_column(Date, default=None)
    reference: Mapped[str | None] = mapped_column(String(120), default=None)
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True, default=None
    )
    bank_submission_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bank_submissions.id", ondelete="RESTRICT"), index=True, default=None
    )
    status: Mapped[str] = mapped_column(String(12), default=DrawdownStatus.OUTSTANDING.value)
