"""Products and their dangerous-goods data (IMDG)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import ProductCategory
from app.db.base import (
    AuditMixin,
    Base,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class Product(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    SoftDeleteMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "products"
    __table_args__ = (
        enum_check("category", ProductCategory),
        # SKUs are unique among live products; a deleted SKU can be reused.
        Index(
            "uq_products_tenant_sku_live",
            "tenant_id",
            "sku",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_products_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
        CheckConstraint(
            "(net_weight_per_unit IS NULL) = (weight_unit IS NULL)", name="weight_has_unit"
        ),
    )

    sku: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    category: Mapped[str] = mapped_column(String(16), default=ProductCategory.OTHER)
    # HS code at the national length of `hs_country`'s tariff schedule (country pack).
    hs_code: Mapped[str | None] = mapped_column(String(12), default=None)
    hs_country: Mapped[str | None] = mapped_column(String(2), default=None)
    # UN/ECE Rec 20 unit the product is sold in (KGM, MTR, C62...).
    unit: Mapped[str] = mapped_column(String(8))
    default_packing: Mapped[str | None] = mapped_column(String(200), default=None)
    net_weight_per_unit: Mapped[Decimal | None] = mapped_column(default=None)
    weight_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    origin_country: Mapped[str | None] = mapped_column(String(2), default=None)
    is_dg: Mapped[bool] = mapped_column(default=False)
    # Grade, spec, shelf life, certifications... Typed per category in the service layer.
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class ProductDGInfo(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "product_dg_info"
    __table_args__ = (
        CheckConstraint("un_number ~ '^[0-9]{4}$'", name="un_number_format"),
        CheckConstraint(
            "packing_group IS NULL OR packing_group IN ('I', 'II', 'III')",
            name="packing_group_valid",
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), unique=True
    )
    un_number: Mapped[str] = mapped_column(String(4))
    proper_shipping_name: Mapped[str] = mapped_column(String(300))
    imdg_class: Mapped[str] = mapped_column(String(8))
    subsidiary_risks: Mapped[list[str]] = mapped_column(ARRAY(String(8)), default=list)
    packing_group: Mapped[str | None] = mapped_column(String(3), default=None)
    marine_pollutant: Mapped[bool] = mapped_column(default=False)
    flash_point_c: Mapped[Decimal | None] = mapped_column(default=None)
    ems: Mapped[str | None] = mapped_column(String(20), default=None)
