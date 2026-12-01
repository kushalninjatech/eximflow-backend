"""CAS Registry Numbers: shape (cas.org), check digit (weighted sum mod 10), and python-stdnum as an
independent oracle (ADR 0011)."""

from __future__ import annotations

import random

import pytest
from stdnum import casrn as std_casrn

from app.validators.cas import cas_check_digit, normalize_cas, validate_cas
from app.validators.codes import ValidationCode

RNG = random.Random(7732)


@pytest.mark.parametrize(
    "number",
    [
        "107-07-3",  # cas.org's worked example
        "7732-18-5",  # water
        "67-64-1",  # acetone
        "108-88-3",  # toluene
        "64-17-5",  # ethanol
        "7647-14-5",  # sodium chloride
        "1336-21-6",
        "50-00-0",
    ],
)
def test_published_numbers_validate(number: str) -> None:
    result = validate_cas(number)
    assert result.ok, result.issues
    assert result.value == number


@pytest.mark.parametrize(
    ("raw", "normalised"),
    [
        (" 67-64-1 ", "67-64-1"),
        ("67641", "67-64-1"),
        ("7732 18 5", "7732-18-5"),
        ("CAS 7732-18-5", "7732-18-5"),
        ("cas no. 64-17-5", "64-17-5"),
    ],
)
def test_normalises_spacing_and_prefix(raw: str, normalised: str) -> None:
    assert normalize_cas(raw) == normalised
    assert validate_cas(raw).value == normalised


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "1-23-4", "12345678-12-3", "67-6-41", "67-64-12", "AB-CD-E", "\uff16\uff17-64-1"],
)
def test_bad_shapes_are_format_errors(bad: str) -> None:
    result = validate_cas(bad)
    assert not result.ok
    assert result.code in {ValidationCode.CAS_FORMAT, ValidationCode.REQUIRED}


def test_wrong_check_digit_is_an_error_naming_the_expected_digit() -> None:
    result = validate_cas("67-64-2")
    assert not result.ok
    assert result.code is ValidationCode.CAS_CHECK_DIGIT
    assert result.errors[0].params["expected"] == "1"


def test_check_digit_of_the_cas_example() -> None:
    assert cas_check_digit("10707") == 3


@pytest.mark.parametrize("body_length", range(4, 10))
def test_matches_python_stdnum_on_random_bodies(body_length: int) -> None:
    for _ in range(200):
        body = str(RNG.randint(1, 9)) + "".join(RNG.choices("0123456789", k=body_length - 1))
        digit = cas_check_digit(body)
        number = f"{body[:-2]}-{body[-2:]}-{digit}"
        assert std_casrn.is_valid(number), number
        assert validate_cas(number).ok
        wrong = f"{body[:-2]}-{body[-2:]}-{(digit + 1) % 10}"
        assert std_casrn.is_valid(wrong) is validate_cas(wrong).ok is False
