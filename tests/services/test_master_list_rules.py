"""Pure rules for master-list entries: which fields belong to which kind (ADR 0255)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.core.master_list_constants import KIND_FIELDS, EntryKind
from app.schemas.master_list import MasterEntryCreate
from app.services.master_list_service import field_problems

UNIT: dict[str, Any] = {"unit_kind": "weight", "base_code": "KGM", "factor_to_base": Decimal(50)}
PACKAGE: dict[str, Any] = {"length_cm": Decimal(120), "tare_kg": Decimal("35.5")}
PLACE: dict[str, Any] = {"country_code": "IN", "place_kind": "icd", "nearest_port": "INNSA"}
GOOD = {EntryKind.UNIT: UNIT, EntryKind.PACKAGE_TYPE: PACKAGE, EntryKind.PLACE: PLACE}


def _fields(problems: list[Any]) -> set[str]:
    return {str(p["loc"][-1]) for p in problems}


@pytest.mark.parametrize("kind", list(EntryKind))
def test_a_complete_entry_has_no_problems(kind: EntryKind) -> None:
    assert field_problems(kind, GOOD[kind]) == []


@pytest.mark.parametrize("kind", list(EntryKind))
def test_fields_of_other_kinds_are_named(kind: EntryKind) -> None:
    for other in EntryKind:
        if other is kind:
            continue
        stray = {f: GOOD[other][f] for f in GOOD[other] if f in KIND_FIELDS[other]}
        problems = field_problems(kind, {**GOOD[kind], **stray})
        assert _fields(problems) == set(stray)
        assert {p["type"] for p in problems} == {"not_for_kind"}


@pytest.mark.parametrize(
    ("kind", "missing"),
    [
        (EntryKind.UNIT, "unit_kind"),
        (EntryKind.UNIT, "base_code"),
        (EntryKind.UNIT, "factor_to_base"),
        (EntryKind.PLACE, "country_code"),
        (EntryKind.PLACE, "place_kind"),
    ],
)
def test_required_fields_are_named(kind: EntryKind, missing: str) -> None:
    values = {k: v for k, v in GOOD[kind].items() if k != missing}
    problems = field_problems(kind, values)
    assert _fields(problems) == {missing}
    assert problems[0]["type"] == "required"


def test_package_types_need_no_kind_fields() -> None:
    assert field_problems(EntryKind.PACKAGE_TYPE, {}) == []


@pytest.mark.parametrize("code", ["a", "-AB", "ab cd", "A" * 17, "AB!"])
def test_codes_must_match_the_pattern(code: str) -> None:
    with pytest.raises(ValueError, match="validation error"):
        MasterEntryCreate(code=code, name="x")


def test_codes_are_uppercased() -> None:
    assert MasterEntryCreate(code=" bag50 ", name="x").code == "BAG50"


@pytest.mark.parametrize("factor", ["0", "-1", "1.00000000001"])
def test_factor_is_positive_with_ten_decimals(factor: str) -> None:
    with pytest.raises(ValueError, match="validation error"):
        MasterEntryCreate(code="BAG50", name="x", factor_to_base=factor)  # type: ignore[arg-type]
