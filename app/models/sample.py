"""Sample requests and their dispatch (ADR 0137): what a buyer asked to try, how and when it was
sent (courier and tracking number), what the buyer said, what it cost us, and the quotation it led
to. Tenant-scoped with forced RLS (migration 0072). Costs are visible only to roles that may see
costs (ADR 0025)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.sell_constants import SampleFeedback, SampleStatus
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

_SHIPPED = "'dispatched', 'approved', 'rejected', 'converted'"


class Sample(
    EntityScopedMixin,
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    VersionMixin,
    ArchiveMixin,
    Base,
):
    __tablename__ = "samples"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_samples_tenant_ref"),
        enum_check("status", SampleStatus),
        enum_check("feedback_outcome", SampleFeedback, nullable=True),
        CheckConstraint(
            f"status NOT IN ({_SHIPPED}) OR (dispatched_on IS NOT NULL AND courier_name IS NOT NULL)",
            name="dispatch_recorded",
        ),
        CheckConstraint(
            "(feedback_outcome IS NULL) = (feedback_on IS NULL)", name="feedback_has_date"
        ),
        CheckConstraint(
            "status NOT IN ('approved', 'rejected', 'converted') OR feedback_outcome IS NOT NULL",
            name="feedback_recorded",
        ),
        CheckConstraint(
            "status <> 'converted' OR quotation_id IS NOT NULL", name="converted_quote"
        ),
        CheckConstraint(
            "cost_currency IS NULL OR cost_currency ~ '^[A-Z]{3}$'", name="cost_currency_format"
        ),
        CheckConstraint(
            "(goods_cost IS NULL AND courier_cost IS NULL) OR cost_currency IS NOT NULL",
            name="costs_have_currency",
        ),
        CheckConstraint("goods_cost IS NULL OR goods_cost >= 0", name="goods_cost_non_negative"),
        CheckConstraint(
            "courier_cost IS NULL OR courier_cost >= 0", name="courier_cost_non_negative"
        ),
        CheckConstraint(
            "required_by IS NULL OR required_by >= requested_on", name="required_after_request"
        ),
        Index("ix_samples_board", "tenant_id", "status", "created_at"),
        Index(
            "ix_samples_ref_trgm",
            "ref",
            postgresql_using="gin",
            postgresql_ops={"ref": "gin_trgm_ops"},
        ),
    )

    ref: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default=SampleStatus.REQUESTED)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    # The enquiry it was asked for, when there is one (ENQ-03).
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("requirements.id", ondelete="RESTRICT"), default=None, index=True
    )
    requested_on: Mapped[date] = mapped_column(Date)
    required_by: Mapped[date | None] = mapped_column(Date, default=None)
    purpose: Mapped[str | None] = mapped_column(String(500), default=None)
    ship_to: Mapped[str | None] = mapped_column(Text, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    prepared_on: Mapped[date | None] = mapped_column(Date, default=None)
    courier_name: Mapped[str | None] = mapped_column(String(120), default=None)
    tracking_number: Mapped[str | None] = mapped_column(String(100), default=None)
    dispatched_on: Mapped[date | None] = mapped_column(Date, default=None)
    # When to ask the buyer for feedback (a reminder task on the sample).
    feedback_due_on: Mapped[date | None] = mapped_column(Date, default=None)
    feedback_outcome: Mapped[str | None] = mapped_column(String(16), default=None)
    feedback_notes: Mapped[str | None] = mapped_column(Text, default=None)
    feedback_on: Mapped[date | None] = mapped_column(Date, default=None)
    quotation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quotations.id", ondelete="RESTRICT"), default=None, index=True
    )
    # What the sample cost us (goods and courier), in one currency.
    cost_currency: Mapped[str | None] = mapped_column(String(3), default=None)
    goods_cost: Mapped[Decimal | None] = mapped_column(default=None)
    courier_cost: Mapped[Decimal | None] = mapped_column(default=None)
    status_reason: Mapped[str | None] = mapped_column(String(500), default=None)


class SampleLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "sample_lines"
    __table_args__ = (
        UniqueConstraint("sample_id", "line_no", name="uq_sample_lines_line_no"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    sample_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("samples.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int]
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), default=None, index=True
    )
    description: Mapped[str] = mapped_column(String(1000))
    quantity: Mapped[Decimal]
    # UN/ECE Rec 20 unit code.
    unit: Mapped[str] = mapped_column(String(8))
    notes: Mapped[str | None] = mapped_column(String(500), default=None)
