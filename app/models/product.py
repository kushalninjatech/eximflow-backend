"""Products and their dangerous-goods data (IMDG). Classifications, units and packings live in
`app.models.product_catalog` (ADR 0082)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import ProductCategory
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


class Product(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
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
            postgresql_where=text("archived_at IS NULL"),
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
        CheckConstraint(
            "cas_number IS NULL OR cas_number ~ '^[0-9]{2,7}-[0-9]{2}-[0-9]$'",
            name="cas_number_format",
        ),
        CheckConstraint("variant_of_id IS NULL OR variant_of_id <> id", name="variant_not_self"),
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
    # PRD-03a (ADR 0082): the description customs see, the chemical/technical name, the CAS
    # Registry Number (check digit validated) and the commercial grade.
    customs_description: Mapped[str | None] = mapped_column(Text, default=None)
    technical_name: Mapped[str | None] = mapped_column(String(300), default=None)
    cas_number: Mapped[str | None] = mapped_column(String(12), default=None)
    grade: Mapped[str | None] = mapped_column(String(100), default=None)
    # Lineage of a product duplicated as a variant (`POST /products/{id}/duplicate`).
    variant_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"), default=None, index=True
    )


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
