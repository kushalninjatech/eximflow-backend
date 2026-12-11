"""Pure rules: which edits to a master-list entry are guarded while records use it (#896)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.master_list_constants import EntryKind
from app.services.master_list_service import guarded_changes

UNIT = SimpleNamespace(
    code="BAG50", name="Bag", unit_kind="weight", base_code="KGM", factor_to_base=Decimal(50)
)
PACKAGE = SimpleNamespace(code="CRT-L", name="Crate", length_cm=Decimal(120), tare_kg=Decimal(35))
PLACE = SimpleNamespace(code="ICDXYZ", name="Depot", country_code="IN", nearest_port="INNSA")


@pytest.mark.parametrize(
    ("kind", "entry", "changes", "expected"),
    [
        (EntryKind.UNIT, UNIT, {"name": "Sack", "notes": "x"}, []),
        (EntryKind.UNIT, UNIT, {"factor_to_base": Decimal("50.0000000000")}, []),
        (EntryKind.UNIT, UNIT, {"code": "BAG50", "base_code": "KGM", "unit_kind": "weight"}, []),
        (EntryKind.UNIT, UNIT, {"factor_to_base": Decimal(40)}, ["factor_to_base"]),
        (EntryKind.UNIT, UNIT, {"code": "BAG55"}, ["code"]),
        (
            EntryKind.UNIT,
            UNIT,
            {"unit_kind": "volume", "base_code": "LTR", "factor_to_base": Decimal(1), "code": "B"},
            ["base_code", "code", "factor_to_base", "unit_kind"],
        ),
        (EntryKind.PACKAGE_TYPE, PACKAGE, {"length_cm": Decimal(1), "tare_kg": Decimal(2)}, []),
        (EntryKind.PACKAGE_TYPE, PACKAGE, {"name": "Big crate"}, []),
        (EntryKind.PACKAGE_TYPE, PACKAGE, {"code": "CRT-XL"}, ["code"]),
        (EntryKind.PLACE, PLACE, {"country_code": "AE", "nearest_port": "AEJEA"}, []),
        (EntryKind.PLACE, PLACE, {"code": "ICDABC"}, ["code"]),
    ],
)
def test_guarded_changes(
    kind: EntryKind, entry: Any, changes: dict[str, Any], expected: list[str]
) -> None:
    assert guarded_changes(kind, entry, changes) == expected


def test_unit_fields_are_not_guarded_for_other_kinds() -> None:
    assert guarded_changes(EntryKind.PACKAGE_TYPE, PACKAGE, {"base_code": "KGM"}) == []
