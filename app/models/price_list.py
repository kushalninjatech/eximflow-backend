"""Price lists (PRL-01..04, ADR 0083): a currency, an Incoterm basis, a validity window, whom the list
applies to (named buyers, buyer countries, or everyone) and lines with quantity breaks.

Unit prices keep 4 decimals and are never rounded to the currency's minor unit (ADR 0023 §1);
quantities carry the line's UN/ECE unit. A list is a record subject (`price_list`): files,
comments, tasks and history work on it (ADR 0075). Archived, never deleted (ADR 0074).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.order_constants import IncotermCode
from app.core.pricing_constants import PriceListStatus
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


class PriceList(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "price_lists"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ref", name="uq_price_lists_tenant_ref"),
        enum_check("status", PriceListStatus),
        enum_check("incoterm", IncotermCode, nullable=True),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name="validity_order",
        ),
        Index("ix_price_lists_status", "tenant_id", "status"),
        # Cross-record search and lookup by number and name (ADR 0075).
        Index(
            "ix_price_lists_ref_trgm",
            "ref",
            postgresql_using="gin",
            postgresql_ops={"ref": "gin_trgm_ops"},
        ),
        Index(
            "ix_price_lists_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )

    ref: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default=PriceListStatus.DRAFT)
    currency: Mapped[str] = mapped_column(String(3))
    incoterm: Mapped[str | None] = mapped_column(String(3), default=None)
    incoterm_place: Mapped[str | None] = mapped_column(String(200), default=None)
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    # Buyer countries (ISO alpha-2) the list applies to; named buyers are `price_list_buyers`.
    # Neither: a general list.
    countries: Mapped[list[str]] = mapped_column(ARRAY(String(2)), default=list)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    cloned_from_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("price_lists.id", ondelete="RESTRICT"), default=None
    )


class PriceListBuyer(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "price_list_buyers"
    __table_args__ = (
        UniqueConstraint("price_list_id", "party_id", name="uq_price_list_buyers_party"),
    )

    price_list_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("price_lists.id", ondelete="CASCADE"), index=True
    )
    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )


class PriceListLine(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "price_list_lines"
    __table_args__ = (
        # One line per product, packing (or none) and unit in a list.
        UniqueConstraint(
            "price_list_id",
            "product_id",
            "packing_id",
            "unit",
            name="uq_price_list_lines_item",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("moq IS NULL OR moq > 0", name="moq_positive"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    price_list_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("price_lists.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    packing_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("product_packings.id", ondelete="RESTRICT"), default=None, index=True
    )
    # UN/ECE Rec 20 unit the price is per (and MOQ and breaks are in).
    unit: Mapped[str] = mapped_column(String(8))
    moq: Mapped[Decimal | None] = mapped_column(default=None)
    unit_price: Mapped[Decimal] = mapped_column()
    position: Mapped[int] = mapped_column(default=0)
    notes: Mapped[str | None] = mapped_column(String(500), default=None)


class PriceListBreak(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """From `min_quantity` (in the line's unit) upwards the line's price is `unit_price`."""

    __tablename__ = "price_list_breaks"
    __table_args__ = (
        UniqueConstraint("line_id", "min_quantity", name="uq_price_list_breaks_quantity"),
        CheckConstraint("min_quantity > 0", name="min_quantity_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
    )

    line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("price_list_lines.id", ondelete="CASCADE"), index=True
    )
    min_quantity: Mapped[Decimal] = mapped_column()
    unit_price: Mapped[Decimal] = mapped_column()
