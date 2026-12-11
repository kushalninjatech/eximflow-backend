"""Custom package types on product packings (#894; ADR 0255, ADR 0082). Pure rules.

A workspace's own package type (master lists, SET-10) is picked per code (the live entry, else
the latest archived), and on a new packing it lends its tare and outer size when the packing
gives none, so gross weight and volume come out right.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final, Protocol

TARE_UNIT: Final = "KGM"
SIZE_UNIT: Final = "CMT"
_SIZE_FIELDS: Final = ("length", "width", "height", "dimension_unit")
_EPOCH: Final = datetime.min.replace(tzinfo=UTC)


class CustomPackageRow(Protocol):  # satisfied by MasterListEntry
    code: str
    name: str
    length_cm: Decimal | None
    width_cm: Decimal | None
    height_cm: Decimal | None
    tare_kg: Decimal | None
    archived_at: datetime | None


def pick_entries(rows: Iterable[CustomPackageRow]) -> dict[str, CustomPackageRow]:
    """One entry per code: the live one, else the latest archived."""
    picked: dict[str, CustomPackageRow] = {}
    for row in rows:
        best = picked.get(row.code)
        if best is None or _rank(row) > _rank(best):
            picked[row.code] = row
    return picked


def _rank(row: CustomPackageRow) -> tuple[bool, datetime]:
    if row.archived_at is None:
        return (True, _EPOCH)
    return (False, row.archived_at)


def packing_defaults(
    entry: CustomPackageRow, values: Mapping[str, Any], sent: Collection[str]
) -> dict[str, Any]:
    """The tare and size to fill on a new packing (rules in §2 Decisions); {} when none apply.

    Tare: neither tare nor gross sent, a net weight given, the type has a tare and the packing
    weighs in KGM (sent or defaulted); no unit conversion. Size: no size field sent and the type
    has all three dimensions (in centimetres)."""

    def given(field: str) -> bool:
        return field in sent or values.get(field) is not None

    out: dict[str, Any] = {}
    if (
        not given("tare_weight")
        and not given("gross_weight")
        and values.get("net_weight") is not None
        and entry.tare_kg is not None
        and (values.get("weight_unit") or TARE_UNIT) == TARE_UNIT
    ):
        out["tare_weight"] = entry.tare_kg
    size = (entry.length_cm, entry.width_cm, entry.height_cm)
    if not any(given(f) for f in _SIZE_FIELDS) and all(d is not None for d in size):
        out["length"], out["width"], out["height"] = size
        out["dimension_unit"] = SIZE_UNIT
    return out
