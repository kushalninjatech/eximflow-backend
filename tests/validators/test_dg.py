"""Dangerous goods UN number / class / packing group consistency."""

from __future__ import annotations

import pytest

from app.validators.codes import ValidationCode
from app.validators.dg import (
    SAMPLE_DG_TABLE,
    DgEntry,
    InMemoryDgTable,
    check_dg_consistency,
    normalize_hazard_class,
    normalize_packing_group,
    normalize_un_number,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1263", "UN1263"), ("UN1263", "UN1263"), ("un 1263", "UN1263"), ("UN-1263", "UN1263"),
     ("0004", "UN0004"), (" UN 3480 ", "UN3480")],
)  # fmt: skip
def test_un_number_normalisation(raw: str, expected: str) -> None:
    assert normalize_un_number(raw).value == expected


@pytest.mark.parametrize("raw", ["", "126", "12634", "UN0000", "NA1993", "ID8000", "UNXXXX"])
def test_bad_un_numbers(raw: str) -> None:
    assert normalize_un_number(raw).code is ValidationCode.UN_NUMBER_FORMAT


VALID_CLASSES = [
    *(f"1.{d}" for d in range(1, 7)),
    *(f"1.{d}{g}" for d in range(1, 7) for g in "ABCDEFGHJKLNS"),
    "2.1", "2.2", "2.3", "3", "4.1", "4.2", "4.3", "5.1", "5.2", "6.1", "6.2", "7", "8", "9",
]  # fmt: skip


@pytest.mark.parametrize("cls", VALID_CLASSES)
def test_valid_classes(cls: str) -> None:
    assert normalize_hazard_class(cls).value == cls
    assert normalize_hazard_class(f"Class {cls.lower()}").value == cls


@pytest.mark.parametrize(
    "raw", ["", "0", "10", "1", "1.7", "1.4I", "1.4M", "2", "2.4", "3.1", "4", "4.4", "5", "5.3",
            "6", "6.3", "7.1", "8.1", "9.1", "X"],
)  # fmt: skip
def test_invalid_classes(raw: str) -> None:
    assert normalize_hazard_class(raw).code is ValidationCode.DG_CLASS_FORMAT


@pytest.mark.parametrize(
    ("raw", "pg"),
    [("I", "I"), ("ii", "II"), ("III", "III"), ("1", "I"), ("2", "II"), ("3", "III"),
     ("PG II", "II"), ("Packing Group III", "III"), ("pg1", "I")],
)  # fmt: skip
def test_packing_groups(raw: str, pg: str) -> None:
    assert normalize_packing_group(raw).value == pg


@pytest.mark.parametrize("raw", ["IV", "4", "0", "A", "PG"])
def test_bad_packing_groups(raw: str) -> None:
    assert normalize_packing_group(raw).code is ValidationCode.PACKING_GROUP_FORMAT


@pytest.mark.parametrize(
    ("un", "cls", "pg"),
    [
        ("UN1263", "3", "I"),
        ("UN1263", "3", "II"),
        ("UN1263", "3", "III"),
        ("1090", "3", "II"),
        ("UN1789", "8", "III"),
        ("UN1950", "2.1", None),
        ("UN1950", "2.2", ""),
        ("UN3480", "9", None),
        ("UN1005", "2.3", None),
        ("UN0336", "1.4G", None),
        ("UN0336", "1.4", None),
        ("UN1942", "5.1", "III"),
        ("UN2814", "6.2", None),
    ],
)
def test_consistent_declarations(un: str, cls: str, pg: str | None) -> None:
    r = check_dg_consistency(un, cls, pg, SAMPLE_DG_TABLE)
    assert r.ok, r.message
    assert r.value is not None
    assert r.value.un_number.startswith("UN")


@pytest.mark.parametrize(
    ("un", "cls", "pg", "code"),
    [
        ("UN9999", "3", "II", ValidationCode.DG_UNKNOWN_UN_NUMBER),
        ("UN1203", "8", "II", ValidationCode.DG_CLASS_MISMATCH),
        ("UN1950", "2.3", None, ValidationCode.DG_CLASS_MISMATCH),
        ("UN1203", "3", "III", ValidationCode.DG_PACKING_GROUP_MISMATCH),
        ("UN1830", "8", "I", ValidationCode.DG_PACKING_GROUP_MISMATCH),
        ("UN1203", "3", None, ValidationCode.DG_PACKING_GROUP_REQUIRED),
        ("UN3480", "9", "II", ValidationCode.DG_PACKING_GROUP_NOT_APPLICABLE),
        ("UN1950", "2.1", "II", ValidationCode.DG_PACKING_GROUP_NOT_APPLICABLE),
        ("UN12", "3", "II", ValidationCode.UN_NUMBER_FORMAT),
        ("UN1203", "3.5", "II", ValidationCode.DG_CLASS_FORMAT),
        ("UN1203", "3", "IV", ValidationCode.PACKING_GROUP_FORMAT),
    ],
)
def test_inconsistent_declarations(un: str, cls: str, pg: str | None, code: ValidationCode) -> None:
    assert check_dg_consistency(un, cls, pg, SAMPLE_DG_TABLE).code is code


def test_messages_name_the_expected_values() -> None:
    r = check_dg_consistency("UN1203", "8", "II", SAMPLE_DG_TABLE)
    assert r.message == "UN1203 is class 3, not 8."
    r = check_dg_consistency("UN1789", "8", "I", SAMPLE_DG_TABLE)
    assert r.message == "UN1789 is packing group II or III, not I."
    r = check_dg_consistency("UN1263", "3", None, SAMPLE_DG_TABLE)
    assert r.message == "UN1263 needs a packing group (I or II or III)."
    r = check_dg_consistency("UN1950", "2.3", None, SAMPLE_DG_TABLE)
    assert r.message == "UN1950 is class 2.1 or 2.2, not 2.3."


def test_format_errors_are_all_reported() -> None:
    r = check_dg_consistency("x", "y", "z", SAMPLE_DG_TABLE)
    assert r.codes == (
        ValidationCode.UN_NUMBER_FORMAT,
        ValidationCode.DG_CLASS_FORMAT,
        ValidationCode.PACKING_GROUP_FORMAT,
    )
    assert r.value is None


@pytest.mark.parametrize(
    ("cls", "pg", "ok"),
    [("3", "II", True), ("8", None, True), ("1.1D", "II", False), ("2.1", "I", False),
     ("5.2", "II", False), ("6.2", "III", False), ("7", "I", False), ("6.1", "I", True),
     ("5.1", "II", True)],
)  # fmt: skip
def test_without_table_only_generic_rules(cls: str, pg: str | None, ok: bool) -> None:
    r = check_dg_consistency("UN1234", cls, pg)
    assert r.ok is ok
    if not ok:
        assert r.code is ValidationCode.DG_PACKING_GROUP_NOT_APPLICABLE


def test_injected_table_is_used() -> None:
    table = InMemoryDgTable([DgEntry("UN1234", "SYNTHETIC LIQUID", "6.1", frozenset({"I"}))])
    assert check_dg_consistency("1234", "6.1", "I", table).ok
    assert not check_dg_consistency("1263", "3", "II", table).ok
    assert table.lookup("UN9999") == ()
