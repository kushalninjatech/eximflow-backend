"""Supplier RFQs (RFQ-01): a request for a price on one product and quantity sent to several
suppliers, each supplier's recorded quote, and the award. Both tables are tenant data under forced
RLS (migration 0523). The buyer-side enquiries (`requirements`) are a different record.

Money is NUMERIC(18,4) + currency; the quantity carries its unit. The RFQ is entity-scoped
(ADR 0130): the `set_entity_id` trigger fills the entity.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import IncotermCode, SupplierRfqStatus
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


class SupplierRfq(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    EntityScopedMixin,
    Base,
):
    __tablename__ = "supplier_rfqs"
    __table_args__ = (
        Index("uq_supplier_rfqs_tenant_ref", "tenant_id", "ref", unique=True),
        enum_check("status", SupplierRfqStatus),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("cardinality(supplier_ids) >= 1", name="has_supplier"),
        CheckConstraint(
            "status <> 'cancelled' OR status_reason IS NOT NULL", name="cancelled_has_reason"
        ),
        CheckConstraint(
            "status NOT IN ('awarded', 'closed') OR awarded_quote_id IS NOT NULL",
            name="awarded_has_quote",
        ),
        Index("ix_supplier_rfqs_status", "tenant_id", "status", "created_at"),
        Index("ix_supplier_rfqs_created", "tenant_id", "created_at", "id"),
    )

    # RFQ-26-0001, from the `supplier_rfq` series at creation.
    ref: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default=SupplierRfqStatus.DRAFT)
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[Decimal] = mapped_column()
    unit: Mapped[str] = mapped_column(String(8))
    needed_by: Mapped[date | None] = mapped_column(Date, default=None)
    # The suppliers asked, in the order the buyer listed them.
    supplier_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()))
    awarded_quote_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "supplier_rfq_quotes.id",
            ondelete="RESTRICT",
            use_alter=True,
            name="fk_supplier_rfqs_awarded_quote_id_supplier_rfq_quotes",
        ),
        default=None,
    )
    purchase_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="RESTRICT"), default=None, index=True
    )
    # Why it was cancelled (or closed).
    status_reason: Mapped[str | None] = mapped_column(Text, default=None)


class SupplierRfqQuote(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One supplier's latest quote on an RFQ; a second quote replaces the first (the audit trail
    keeps what it said)."""

    __tablename__ = "supplier_rfq_quotes"
    __table_args__ = (
        UniqueConstraint("rfq_id", "supplier_id", name="uq_supplier_rfq_quotes_supplier"),
        enum_check("incoterm", IncotermCode, nullable=True),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("lead_time_days IS NULL OR lead_time_days >= 0", name="lead_time_valid"),
    )

    rfq_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("supplier_rfqs.id", ondelete="RESTRICT"), index=True
    )
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    unit_price: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    lead_time_days: Mapped[int | None] = mapped_column(Integer, default=None)
    valid_until: Mapped[date | None] = mapped_column(Date, default=None)
    incoterm: Mapped[str | None] = mapped_column(String(3), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    received_at: Mapped[datetime] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
