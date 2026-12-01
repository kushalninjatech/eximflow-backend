"""Shared check-digit algorithms against published vectors and an independent implementation."""

from __future__ import annotations

import random

import pytest
from stdnum import luhn as std_luhn
from stdnum.iso7064 import mod_11_10 as std_mod_11_10
from stdnum.iso7064 import mod_97_10 as std_mod_97_10

from app.validators.checksums import (
    ALNUM36,
    alnum_to_int_string,
    iso7064_mod11_10_check,
    luhn_check_char,
    luhn_checksum,
    luhn_valid,
    mod97,
    weighted_sum,
)

RNG = random.Random(6346)


def test_luhn_published_vector() -> None:
    # ISO/IEC 7812-1 annex example.
    assert luhn_valid("79927398713")
    assert not luhn_valid("79927398710")
    assert luhn_check_char("7992739871") == "3"


@pytest.mark.parametrize("bad", ["", "12a4", "١٢٣"])
def test_luhn_rejects_non_digits(bad: str) -> None:
    assert not luhn_valid(bad)


@pytest.mark.parametrize("payload", ["".join(RNG.choices("0123456789", k=n)) for n in range(1, 40)])
def test_luhn_matches_independent_implementation(payload: str) -> None:
    assert luhn_check_char(payload) == std_luhn.calc_check_digit(payload)
    assert luhn_checksum(payload) == std_luhn.checksum(payload)


@pytest.mark.parametrize("payload", ["".join(RNG.choices(ALNUM36, k=n)) for n in range(1, 30)])
def test_luhn_mod36_matches_independent_implementation(payload: str) -> None:
    assert luhn_check_char(payload, ALNUM36) == std_luhn.calc_check_digit(payload, ALNUM36)
    assert luhn_valid(payload + luhn_check_char(payload, ALNUM36), ALNUM36)


@pytest.mark.parametrize("payload", ["".join(RNG.choices("0123456789", k=n)) for n in range(1, 30)])
def test_mod11_10_matches_iso7064(payload: str) -> None:
    assert iso7064_mod11_10_check(payload) == std_mod_11_10.calc_check_digit(payload)


@pytest.mark.parametrize("text", ["".join(RNG.choices(ALNUM36, k=n)) for n in range(2, 30)])
def test_mod97_matches_iso7064(text: str) -> None:
    assert mod97(text) == std_mod_97_10.checksum(text)


def test_alnum_expansion() -> None:
    assert alnum_to_int_string("A0Z9") == "100359"


def test_weighted_sum_pairs_from_left_and_stops_at_shorter() -> None:
    assert weighted_sum("1234", (1, 2, 3)) == 1 + 4 + 9
    assert weighted_sum("12", (5, 5, 5)) == 15
