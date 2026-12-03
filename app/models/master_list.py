"""The workspace's own units, package types and places (SET-10; ADR 0255): one tenant table with a
`kind` discriminator and kind-specific nullable columns. Archived, never deleted."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import CheckConstraint, Index, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.master_list_constants import CODE_PATTERN, EntryKind, PlaceKind
from app.core.reference_constants import UnitKind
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

_UNIT_COLUMNS = ("unit_kind", "symbol", "base_code", "factor_to_base")
_PACKAGE_COLUMNS = ("length_cm", "width_cm", "height_cm", "tare_kg")
_PLACE_COLUMNS = ("country_code", "subdivision", "place_kind", "nearest_port")


def _only_for(kind: EntryKind, columns: tuple[str, ...]) -> str:
    """`kind` is the only one that may fill `columns`."""
    return f"kind = '{kind.value}' OR (" + " AND ".join(f"{c} IS NULL" for c in columns) + ")"


class MasterListEntry(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "master_list_entries"
    __table_args__ = (
        enum_check("kind", EntryKind),
        enum_check("place_kind", PlaceKind, nullable=True),
        enum_check("unit_kind", UnitKind, nullable=True),
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint(_only_for(EntryKind.UNIT, _UNIT_COLUMNS), name="unit_columns"),
        CheckConstraint(
            _only_for(EntryKind.PACKAGE_TYPE, _PACKAGE_COLUMNS), name="package_columns"
        ),
        CheckConstraint(_only_for(EntryKind.PLACE, _PLACE_COLUMNS), name="place_columns"),
        CheckConstraint(
            "kind <> 'unit' OR (unit_kind IS NOT NULL AND base_code IS NOT NULL"
            " AND factor_to_base IS NOT NULL)",
            name="unit_complete",
        ),
        CheckConstraint(
            "kind <> 'place' OR (country_code IS NOT NULL AND place_kind IS NOT NULL)",
            name="place_complete",
        ),
        CheckConstraint("factor_to_base > 0", name="factor_positive"),
        CheckConstraint(
            "(length_cm IS NULL OR length_cm > 0) AND (width_cm IS NULL OR width_cm > 0)"
            " AND (height_cm IS NULL OR height_cm > 0) AND (tare_kg IS NULL OR tare_kg >= 0)",
            name="dimensions_valid",
        ),
        Index(
            "uq_master_list_entries_code",
            "tenant_id",
            "kind",
            "code",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_master_list_entries_list", "tenant_id", "kind", "code", "id"),
    )

    kind: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # Units.
    unit_kind: Mapped[str | None] = mapped_column(String(16), default=None)
    symbol: Mapped[str | None] = mapped_column(String(16), default=None)
    base_code: Mapped[str | None] = mapped_column(String(3), default=None)
    factor_to_base: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), default=None)
    # Package types: outer size and tare.
    length_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), default=None)
    width_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), default=None)
    height_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), default=None)
    tare_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), default=None)
    # Places.
    country_code: Mapped[str | None] = mapped_column(String(2), default=None)
    subdivision: Mapped[str | None] = mapped_column(String(10), default=None)
    place_kind: Mapped[str | None] = mapped_column(String(16), default=None)
    nearest_port: Mapped[str | None] = mapped_column(String(5), default=None)
