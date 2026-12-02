"""Analytical units on specifications and certificates of analysis: spelling, families and exact
conversions (ADR 0133 §4)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.quality.measures import canonical_unit, convert, same_unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("%", "%"),
        (" % w/w ", "%"),
        ("wt%", "%"),
        ("P1", "%"),
        ("PPM", "ppm"),
        ("mg/kg", "ppm"),
        ("59", "ppm"),
        ("µg/kg", "ppb"),
        ("ug/kg", "ppb"),
        ("g/kg", "g/kg"),
        ("°C", "°C"),
        ("deg C", "°C"),
        ("CEL", "°C"),
        ("°F", "°F"),
        ("K", "K"),
        ("mg/L", "mg/L"),
        ("Hazen", "hazen"),
        ("  CFU / g ", "cfu / g"),
        (None, None),
        ("", None),
    ],
)
def test_canonical_spellings(raw: str | None, expected: str | None) -> None:
    assert canonical_unit(raw) == expected


@pytest.mark.parametrize(
    ("value", "src", "dst", "expected"),
    [
        (Decimal("0.5"), "%", "ppm", Decimal("5000")),
        (Decimal("120"), "mg/kg", "%", Decimal("0.012")),
        (Decimal("120"), "ppm", "mg/kg", Decimal("120")),
        (Decimal("2"), "g/kg", "%", Decimal("0.2")),
        (Decimal("250"), "ppb", "ppm", Decimal("0.25")),
        (Decimal("1.5"), "g/100 g", "%", Decimal("1.5")),
        (Decimal("0.4"), "g/L", "mg/L", Decimal("400")),
        (Decimal("100"), "°C", "K", Decimal("373.15")),
        (Decimal("212"), "°F", "°C", Decimal("100")),
        (Decimal("-40"), "°C", "°F", Decimal("-40")),
        (Decimal("7"), "hazen", "Hazen", Decimal("7")),
    ],
)
def test_conversions_are_exact(value: Decimal, src: str, dst: str, expected: Decimal) -> None:
    result = convert(value, src, dst)
    assert result is not None
    assert result == expected


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        ("%", "mg/L"),  # mass fraction vs concentration in a liquid needs a density
        ("% v/v", "%"),  # volume fraction is not a mass fraction
        ("°C", "%"),
        ("hazen", "APHA"),  # unknown units compare by spelling only
        ("ppm", "pH"),
    ],
)
def test_units_of_different_families_do_not_convert(src: str, dst: str) -> None:
    assert convert(Decimal(1), src, dst) is None


def test_same_unit_ignores_spelling() -> None:
    assert same_unit("mg/kg", "PPM")
    assert same_unit("%", "% w/w")
    assert not same_unit("%", "% v/v")
    assert same_unit(None, None)
    assert not same_unit("%", None)
