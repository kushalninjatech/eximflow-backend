"""Returns and re-imports (RET-01, RET-02; ADR 0413): goods a buyer rejected, what was agreed for
them (a credit note, a replacement, a repair, a discount, a write-off) and, when they physically
come back, the re-import shipment. Both tables are tenant data under forced RLS (migration 0529).

A return belongs to the original shipment's legal entity (ADR 0130): the `set_entity_id` trigger
fills it from the shipment (or the invoice). Quantities are NUMERIC(18,4) with their unit; a line
points at the shipment line it returns, which bounds what can come back.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import ReturnReason, ReturnResolution, ReturnStatus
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


class TradeReturn(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    EntityScopedMixin,
    Base,
):
    __tablename__ = "returns"
    __table_args__ = (
        Index("uq_returns_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("status", ReturnStatus),
        enum_check("resolution", ReturnResolution),
        CheckConstraint(
            "status <> 'cancelled' OR status_reason IS NOT NULL", name="cancelled_has_reason"
        ),
        # Only a credit-note return books a credit note; only goods that come back are re-imported.
        CheckConstraint(
            "invoice_note_id IS NULL OR resolution = 'credit_note'", name="note_for_credit_note"
        ),
        CheckConstraint(
            "reimport_shipment_id IS NULL OR physical_return", name="reimport_when_physical"
        ),
        Index("ix_returns_status", "tenant_id", "status", "created_at"),
        Index("ix_returns_created", "tenant_id", "created_at", "id"),
    )

    # RET-26-0001, from the `return` series at creation.
    ref: Mapped[str] = mapped_column(String(32))
    buyer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), default=None, index=True
    )
    resolution: Mapped[str] = mapped_column(String(16))
    physical_return: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(16), default=ReturnStatus.OPEN)
    # Why it was cancelled (or the note given with another move).
    status_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # The credit note booked when a `credit_note` return was agreed (ADR 0102 flow).
    invoice_note_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoice_notes.id", ondelete="RESTRICT"), default=None
    )
    # The import shipment that brings the goods back.
    reimport_shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), default=None
    )


class TradeReturnLine(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """What comes back: part of one shipment line, with why. `invoice_line_id` is kept for when
    invoices carry lines of their own; today the invoice's lines are its shipment's (ADR 0413)."""

    __tablename__ = "return_lines"
    __table_args__ = (
        enum_check("reason", ReturnReason),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "(value_amount IS NULL) = (value_currency IS NULL)", name="value_has_currency"
        ),
    )

    return_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("returns.id", ondelete="CASCADE"), index=True
    )
    # SET NULL: removing a shipment line never fails on a return that named it.
    shipment_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipment_lines.id", ondelete="SET NULL"), default=None, index=True
    )
    invoice_line_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[Decimal] = mapped_column()
    unit: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(Text, default=None)
    # The line's value frozen when the return was agreed (what the credit note booked); null
    # while open, when the value is read from the shipment line.
    value_amount: Mapped[Decimal | None] = mapped_column(default=None)
    value_currency: Mapped[str | None] = mapped_column(String(3), default=None)
