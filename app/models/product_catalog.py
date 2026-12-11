"""What a product is called at each border, how it is counted and how it is packed (ADR 0082).

- `ProductClassification`: the national tariff codes of one product in one country (export and/or
  import code), validated by that country's pack when written.
- `ProductUnit`: a conversion from another UN/ECE Rec 20 unit to the product's own unit
  (1 bag = 25 kg). Replaced as a set; part of the product record (its history is the product's).
- `ProductPacking`: a packing configuration (package type, quantity per package, inner packs,
  weights, dimensions, pallet and container fill). Archived, never deleted (ADR 0074).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
)

_TARIFF_CODE = "^[0-9]{4,12}$"


class ProductClassification(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    __tablename__ = "product_classifications"
    __table_args__ = (
        UniqueConstraint("product_id", "country", name="uq_product_classifications_country"),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country_format"),
        CheckConstraint(
            f"export_code IS NULL OR export_code ~ '{_TARIFF_CODE}'", name="export_code_format"
        ),
        CheckConstraint(
            f"import_code IS NULL OR import_code ~ '{_TARIFF_CODE}'", name="import_code_format"
        ),
        CheckConstraint("export_code IS NOT NULL OR import_code IS NOT NULL", name="has_a_code"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    country: Mapped[str] = mapped_column(String(2))
    # Digits only, at the length the country's pack allows for that direction.
    export_code: Mapped[str | None] = mapped_column(String(12), default=None)
    import_code: Mapped[str | None] = mapped_column(String(12), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)


class ProductUnit(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "product_units"
    __table_args__ = (
        UniqueConstraint("product_id", "unit", name="uq_product_units_unit"),
        CheckConstraint("factor > 0", name="factor_positive"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    # UN/ECE Rec 20 code (reference `units`); never the product's own unit.
    unit: Mapped[str] = mapped_column(String(8))
    # 1 `unit` = `factor` times the product's unit.
    factor: Mapped[Decimal] = mapped_column(Numeric(24, 12))
    position: Mapped[int] = mapped_column(default=0)


class ProductPacking(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "product_packings"
    __table_args__ = (
        Index(
            "uq_product_packings_default",
            "tenant_id",
            "product_id",
            unique=True,
            postgresql_where=text("is_default AND archived_at IS NULL"),
        ),
        CheckConstraint("package_type ~ '^[A-Z0-9][A-Z0-9_-]{1,7}$'", name="package_type_format"),
        CheckConstraint(
            "inner_package_type IS NULL OR inner_package_type ~ '^[A-Z0-9][A-Z0-9_-]{1,7}$'",
            name="inner_package_type_format",
        ),
        CheckConstraint("quantity_per_package > 0", name="quantity_positive"),
        CheckConstraint(
            "(inner_package_type IS NULL) = (inner_count IS NULL)", name="inner_complete"
        ),
        CheckConstraint("inner_count IS NULL OR inner_count > 0", name="inner_count_positive"),
        CheckConstraint(
            "(net_weight IS NULL AND tare_weight IS NULL AND gross_weight IS NULL)"
            " = (weight_unit IS NULL)",
            name="weights_have_unit",
        ),
        CheckConstraint(
            "(net_weight IS NULL OR net_weight > 0) AND (tare_weight IS NULL OR tare_weight >= 0)"
            " AND (gross_weight IS NULL OR gross_weight > 0)",
            name="weights_valid",
        ),
        CheckConstraint(
            "(length IS NULL) = (width IS NULL) AND (width IS NULL) = (height IS NULL)"
            " AND (height IS NULL) = (dimension_unit IS NULL)"
            " AND (height IS NULL) = (volume_cbm IS NULL)",
            name="dimensions_complete",
        ),
        CheckConstraint(
            "length IS NULL OR (length > 0 AND width > 0 AND height > 0)",
            name="dimensions_positive",
        ),
        CheckConstraint(
            "packages_per_pallet IS NULL OR packages_per_pallet > 0", name="per_pallet_positive"
        ),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    # UN/ECE Rec 21 package type (DR drum, BG bag, CT carton, PX pallet...) or the workspace's
    # own (master lists, #894).
    package_type: Mapped[str] = mapped_column(String(8))
    quantity_per_package: Mapped[Decimal] = mapped_column()
    # Rec 20 unit of `quantity_per_package`; converts to the product's unit.
    quantity_unit: Mapped[str] = mapped_column(String(8))
    inner_package_type: Mapped[str | None] = mapped_column(String(8), default=None)
    inner_count: Mapped[int | None] = mapped_column(default=None)
    # Per package, in `weight_unit` (Rec 20 weight unit).
    net_weight: Mapped[Decimal | None] = mapped_column(default=None)
    tare_weight: Mapped[Decimal | None] = mapped_column(default=None)
    gross_weight: Mapped[Decimal | None] = mapped_column(default=None)
    weight_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    # Outer dimensions per package, in `dimension_unit` (Rec 20 length unit); `volume_cbm` is
    # computed from them (cubic metres, 6 decimals: a 5 cm cube is 0.000125 m³).
    length: Mapped[Decimal | None] = mapped_column(default=None)
    width: Mapped[Decimal | None] = mapped_column(default=None)
    height: Mapped[Decimal | None] = mapped_column(default=None)
    dimension_unit: Mapped[str | None] = mapped_column(String(8), default=None)
    volume_cbm: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), default=None)
    packages_per_pallet: Mapped[int | None] = mapped_column(default=None)
    # [{container_type: ISO 6346 code, packages: int}]: how many packages fill each container.
    container_fill: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    is_default: Mapped[bool] = mapped_column(default=False)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
