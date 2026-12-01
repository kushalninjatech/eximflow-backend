"""ISO 6346 container numbers and size/type codes."""

from __future__ import annotations

from decimal import Decimal

import pytest
from stdnum import iso6346

from app.validators.codes import ValidationCode
from app.validators.container import (
    ALIASES,
    HEIGHT_CODES,
    LENGTH_CODES,
    TYPE_CODES,
    container_check_digit,
    describe_container_type,
    format_container_number,
    normalize_container_number,
    validate_container_number,
    validate_container_type,
)
from tests.validators.synth import container_numbers, mutate_digit

VALID = container_numbers(seed=1, n=300)


def test_bic_code_example_from_standard() -> None:
    # BIC's published example: CSQU 305438 3.
    assert container_check_digit("CSQU305438") == 3
    assert validate_container_number("CSQU3054383").ok


@pytest.mark.parametrize("number", VALID)
def test_synthetic_numbers_validate_and_agree_with_oracle(number: str) -> None:
    r = validate_container_number(number)
    assert r.ok, r.message
    assert r.value == number
    assert iso6346.is_valid(number)


@pytest.mark.parametrize("number", VALID[:80])
def test_any_single_digit_change_in_serial_is_caught(number: str) -> None:
    if validate_container_number(number).warnings:
        return  # remainder-10 serials lose the guarantee (that's why they carry a warning)
    for i in range(4, 11):
        bad = mutate_digit(number, i)
        r = validate_container_number(bad)
        # mod 11 detects every single-digit substitution, except where the "mod 10" fold maps
        # remainder 10 onto 0; those serials always carry the check-digit-ten warning.
        assert (
            r.code is ValidationCode.CONTAINER_CHECK_DIGIT
            or ValidationCode.CONTAINER_CHECK_DIGIT_TEN in r.codes
        ), bad


@pytest.mark.parametrize("number", VALID[:50])
def test_adjacent_transpositions_are_caught(number: str) -> None:
    if validate_container_number(number).warnings:
        return  # remainder-10 serials lose the guarantee (that's why they carry a warning)
    for i in range(4, 10):
        if number[i] == number[i + 1]:
            continue
        swapped = number[:i] + number[i + 1] + number[i] + number[i + 2 :]
        r = validate_container_number(swapped)
        assert not r.ok or ValidationCode.CONTAINER_CHECK_DIGIT_TEN in r.codes


@pytest.mark.parametrize("category", ["J", "Z"])
def test_other_equipment_categories(category: str) -> None:
    for n in container_numbers(seed=2, n=20, category=category):
        assert validate_container_number(n).ok


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("csqu 305438 3", "CSQU3054383"),
        ("CSQU-305438-3", "CSQU3054383"),
        ("CSQU.305438/3", "CSQU3054383"),
        ("\tCSQU305438 3\n", "CSQU3054383"),
    ],
)
def test_normalisation(raw: str, expected: str) -> None:
    assert normalize_container_number(raw) == expected
    assert validate_container_number(raw).value == expected


@pytest.mark.parametrize("number", VALID[:40])
def test_format_round_trip(number: str) -> None:
    printed = format_container_number(number)
    assert printed == f"{number[:4]} {number[4:10]} {number[10]}"
    assert validate_container_number(printed).value == number


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("   ", ValidationCode.REQUIRED),
        ("CSQU305438", ValidationCode.CONTAINER_FORMAT),
        ("CSQU30543833", ValidationCode.CONTAINER_FORMAT),
        ("CSQ3054383", ValidationCode.CONTAINER_FORMAT),
        ("C5QU3054383", ValidationCode.CONTAINER_FORMAT),
        ("CSQU30543B3", ValidationCode.CONTAINER_FORMAT),
        ("CSQX3054383", ValidationCode.CONTAINER_CATEGORY),
        ("CSQA3054383", ValidationCode.CONTAINER_CATEGORY),
        ("CSQU3054384", ValidationCode.CONTAINER_CHECK_DIGIT),
        ("ÇSQU3054383", ValidationCode.CONTAINER_FORMAT),
    ],
)
def test_invalid_numbers(raw: str, code: ValidationCode) -> None:
    assert validate_container_number(raw).code is code


def test_check_digit_ten_is_accepted_as_zero_with_warning() -> None:
    warned = []
    for n in container_numbers(seed=3, n=600):
        r = validate_container_number(n)
        assert r.ok
        if r.warnings:
            assert r.warnings[0].code is ValidationCode.CONTAINER_CHECK_DIGIT_TEN
            assert n[10] == "0"
            warned.append(n)
    # about 1 in 11 serials has remainder 10
    assert 20 < len(warned) < 100


# --- size / type codes ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "teu", "group", "reefer", "high_cube"),
    [
        ("22G1", Decimal(1), "GP", False, False),
        ("22G0", Decimal(1), "GP", False, False),
        ("42G1", Decimal(2), "GP", False, False),
        ("45G1", Decimal(2), "GP", False, True),
        ("L5G1", Decimal("2.25"), "GP", False, True),
        ("22R1", Decimal(1), "RT", True, False),
        ("42R1", Decimal(2), "RT", True, False),
        ("45R1", Decimal(2), "RT", True, True),
        ("22U1", Decimal(1), "UT", False, False),
        ("42U1", Decimal(2), "UT", False, False),
        ("22P1", Decimal(1), "PF", False, False),
        ("42P3", Decimal(2), "PC", False, False),
        ("22T1", Decimal(1), "TN", False, False),
        ("22T6", Decimal(1), "TD", False, False),
        ("22V0", Decimal(1), "VH", False, False),
        ("22B0", Decimal(1), "BU", False, False),
        ("22H5", Decimal(1), "HI", False, False),
        ("22H0", Decimal(1), "HR", True, False),
        ("12G1", Decimal("0.5"), "GP", False, False),
        ("M5G1", Decimal("2.4"), "GP", False, True),
    ],
)
def test_common_size_type_codes(
    code: str, teu: Decimal, group: str, reefer: bool, high_cube: bool
) -> None:
    r = validate_container_type(code)
    assert r.ok
    assert r.value is not None
    assert r.value.code == code
    assert r.value.teu == teu
    assert r.value.group == group
    assert r.value.is_reefer is reefer
    assert r.value.is_high_cube is high_cube
    assert r.value.length in r.value.description


@pytest.mark.parametrize("length", list(LENGTH_CODES))
@pytest.mark.parametrize("height", list(HEIGHT_CODES))
@pytest.mark.parametrize("kind", ["G1", "R1", "U1", "P1", "T1"])
def test_every_length_height_combination_decodes(length: str, height: str, kind: str) -> None:
    decoded = describe_container_type(f"{length}{height}{kind}")
    assert decoded is not None
    assert decoded.teu == LENGTH_CODES[length][1]


@pytest.mark.parametrize("kind", list(TYPE_CODES))
def test_every_type_code_decodes(kind: str) -> None:
    decoded = describe_container_type(f"22{kind}")
    assert decoded is not None
    assert decoded.description.endswith(TYPE_CODES[kind][1])


@pytest.mark.parametrize(("alias", "iso"), list(ALIASES.items()))
def test_aliases(alias: str, iso: str) -> None:
    r = validate_container_type(alias.lower())
    assert r.ok
    assert r.value is not None
    assert r.value.code == iso


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("22G", ValidationCode.CONTAINER_TYPE_FORMAT),
        ("22G11", ValidationCode.CONTAINER_TYPE_FORMAT),
        ("22G#", ValidationCode.CONTAINER_TYPE_FORMAT),
        ("Z2G1", ValidationCode.CONTAINER_TYPE_UNKNOWN),
        ("23G1", ValidationCode.CONTAINER_TYPE_UNKNOWN),
        ("22G9", ValidationCode.CONTAINER_TYPE_UNKNOWN),
        ("22X1", ValidationCode.CONTAINER_TYPE_UNKNOWN),
    ],
)
def test_invalid_type_codes(raw: str, code: ValidationCode) -> None:
    assert validate_container_type(raw).code is code


def test_describe_returns_none_for_wrong_length() -> None:
    assert describe_container_type("22G") is None
