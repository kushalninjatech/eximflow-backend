"""Bills of materials (ADR 0730): which component products go into one unit of a product.

- `ProductBom`: one revision of a product's BOM. Every save inserts revision n+1 as `active` and
  marks revision n `superseded`; a removal marks the active one `retired`. Nothing is edited in
  place, so demand computed from a revision (#674) keeps pointing at what it was computed from.
- `ProductBomLine`: one component: `quantity` of `unit` per one unit of the parent product's own
  unit, with a scrap allowance.

Products are tenant master data, not entity-scoped (ADR 0130); so are BOMs. Unrelated to the
value-based "bill of materials" of origin worksheets (ADR 0287).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.bom_constants import BomStatus
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
)


class ProductBom(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "product_boms"
    __table_args__ = (
        enum_check("status", BomStatus),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint("(status = 'active') = (ended_at IS NULL)", name="ended_when_not_active"),
        UniqueConstraint("tenant_id", "product_id", "revision", name="uq_product_boms_revision"),
        Index(
            "uq_product_boms_active",
            "tenant_id",
            "product_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    revision: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default=BomStatus.ACTIVE)
    note: Mapped[str | None] = mapped_column(String(500), default=None)
    ended_at: Mapped[datetime | None] = mapped_column(default=None)


class ProductBomLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "product_bom_lines"
    __table_args__ = (
        UniqueConstraint("bom_id", "line_no", name="uq_product_bom_lines_line_no"),
        UniqueConstraint("bom_id", "component_product_id", name="uq_product_bom_lines_component"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("scrap_pct >= 0 AND scrap_pct < 100", name="scrap_pct_range"),
    )

    bom_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_boms.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int]
    component_product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    # Per one unit of the parent product's own unit, in `unit` (ADR 0730 §2).
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    # UN/ECE Rec 20, as entered; converts to the component's unit (ADR 0082).
    unit: Mapped[str] = mapped_column(String(8))
    scrap_pct: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal(0), server_default=text("0")
    )
    note: Mapped[str | None] = mapped_column(String(500), default=None)
