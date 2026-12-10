"""Component demand from bills of materials (ADR 0731).

- `ComponentDemand`: what one confirmed sales line needs of one component, computed once at
  confirmation from the product's active BOM (one level). Entity-scoped: the sales order's entity.
  Never recomputed: a later BOM revision or order change only flags it for review.
- `PurchaseOrderLineDemand`: the share of one purchase order line that serves one demand row, so
  one line can serve several sales orders. Read through its demand and purchase order (both
  scoped); a draft PO's line replacement drops its shares (ON DELETE CASCADE).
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
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.bom_constants import DemandReviewReason
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)
from app.db.entities import EntityScopedMixin


class ComponentDemand(EntityScopedMixin, UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "component_demands"
    __table_args__ = (
        enum_check("review_reason", DemandReviewReason, nullable=True),
        CheckConstraint("needs_review = (review_reason IS NOT NULL)", name="review_has_reason"),
        CheckConstraint("order_qty >= 0", name="order_qty_non_negative"),
        CheckConstraint("required_qty >= 0", name="required_qty_non_negative"),
        UniqueConstraint(
            "tenant_id",
            "sales_order_line_id",
            "component_product_id",
            name="uq_component_demands_line_component",
        ),
        Index("ix_component_demands_open", "tenant_id", "component_product_id", "need_by"),
    )

    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True
    )
    # NULL once an amendment removed the line.
    sales_order_line_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sales_order_lines.id", ondelete="SET NULL"), index=True, default=None
    )
    # The finished product the line sells.
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    component_product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    bom_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("product_boms.id", ondelete="RESTRICT"))
    bom_revision: Mapped[int]
    # The BOM line's quantity per one finished unit, in the component's unit.
    quantity_per_unit: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    scrap_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    # In the finished product's unit.
    order_qty: Mapped[Decimal]
    # In the component's unit (`unit`).
    required_qty: Mapped[Decimal]
    unit: Mapped[str] = mapped_column(String(8))
    need_by: Mapped[date | None] = mapped_column(Date, default=None)
    lead_time_days: Mapped[int | None] = mapped_column(default=None)
    needs_review: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    review_reason: Mapped[str | None] = mapped_column(String(16), default=None)
    reviewed_at: Mapped[datetime | None] = mapped_column(default=None)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class PurchaseOrderLineDemand(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "purchase_order_line_demands"
    __table_args__ = (
        UniqueConstraint(
            "purchase_order_line_id",
            "component_demand_id",
            name="uq_purchase_order_line_demands_line_demand",
        ),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True
    )
    purchase_order_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("purchase_order_lines.id", ondelete="CASCADE"), index=True
    )
    component_demand_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("component_demands.id", ondelete="CASCADE"), index=True
    )
    # Denormalised from the demand, for an order's coverage.
    sales_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True
    )
    # In the component's unit.
    quantity: Mapped[Decimal]
