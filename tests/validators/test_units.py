"""Units of measure: Rec 20 codes, aliases and exact Decimal conversions."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.validators.codes import ValidationCode
from app.validators.units import (
    ALIASES,
    UNITS,
    Dimension,
    IncompatibleUnitsError,
    Quantity,
    check_convertible,
    convert,
    normalize_unit,
    unit,
)


@pytest.mark.parametrize("code", list(UNITS))
def test_codes_normalise_to_themselves(code: str) -> None:
    assert normalize_unit(code.lower()).value == code


@pytest.mark.parametrize(("alias", "code"), list(ALIASES.items()))
def test_aliases(alias: str, code: str) -> None:
    assert normalize_unit(alias.lower()).value == code
    assert normalize_unit(f" {alias}. ").value == code


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("ton", ValidationCode.UNIT_AMBIGUOUS),
        ("TONS", ValidationCode.UNIT_AMBIGUOUS),
        ("gallon", ValidationCode.UNIT_AMBIGUOUS),
        ("gal", ValidationCode.UNIT_AMBIGUOUS),
        ("furlong", ValidationCode.UNIT_UNKNOWN),
        ("GR", ValidationCode.UNIT_UNKNOWN),
    ],
)
def test_invalid_units(raw: str, code: ValidationCode) -> None:
    assert normalize_unit(raw).code is code


@pytest.mark.parametrize(
    ("value", "src", "dst", "expected"),
    [
        ("1", "lb", "kg", "0.45359237"),
        ("1000", "kg", "MT", "1"),
        ("2.5", "MT", "kg", "2500"),
        ("1", "kg", "g", "1000"),
        ("16", "oz", "lb", "1"),
        ("1", "STN", "kg", "907.18474"),
        ("1", "LTN", "lb", "2240"),
        ("1", "ft", "m", "0.3048"),
        ("12", "in", "ft", "1"),
        ("1", "in", "cm", "2.54"),
        ("1", "yd", "ft", "3"),
        ("1", "km", "m", "1000"),
        ("1", "cbm", "l", "1000"),
        ("1", "m3", "ft3", None),
        ("1", "ft3", "l", "28.316846592"),
        ("1", "US GAL", "l", "3.785411784"),
        ("1", "ml", "l", "0.001"),
        ("2", "dozen", "pcs", "24"),
        ("1", "gross", "dozen", "12"),
        ("3", "pairs", "pcs", "6"),
        ("5", "pcs", "units", "5"),
    ],
)
def test_conversions(value: str, src: str, dst: str, expected: str | None) -> None:
    got = convert(Decimal(value), src, dst)
    assert isinstance(got, Decimal)
    if expected is not None:
        assert got == Decimal(expected)


@pytest.mark.parametrize(
    "code", [c for c, u in UNITS.items() if u.dimension is not Dimension.COUNT]
)
def test_round_trip_through_base_unit(code: str) -> None:
    base = {"mass": "KGM", "volume": "MTQ", "length": "MTR"}[UNITS[code].dimension.value]
    v = Decimal("123.456")
    back = convert(convert(v, code, base), base, code)
    assert abs(back - v) < Decimal("1e-20")


def test_kg_lb_round_trip_is_exact() -> None:
    assert convert(convert(Decimal("1000"), "kg", "lb"), "lb", "kg").quantize(
        Decimal("1E-18")
    ) == Decimal("1000").quantize(Decimal("1E-18"))


def test_incompatible() -> None:
    with pytest.raises(IncompatibleUnitsError):
        convert(Decimal(1), "kg", "m3")
    r = check_convertible("kg", "cbm")
    assert r.code is ValidationCode.UNIT_INCOMPATIBLE
    assert check_convertible("lbs", "MT").value == ("LBR", "TNE")
    assert check_convertible("ton", "kg").code is ValidationCode.UNIT_AMBIGUOUS


def test_floats_refused() -> None:
    with pytest.raises(TypeError):
        convert(1.5, "kg", "lb")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Quantity(1.5, "kg")  # type: ignore[arg-type]


def test_unknown_unit_raises() -> None:
    with pytest.raises(ValueError, match="ambiguous"):
        unit("ton")
    with pytest.raises(ValueError, match="not a recognised unit"):
        Quantity(Decimal(1), "parsec")


def test_quantity() -> None:
    q = Quantity(Decimal("2204.62262"), "lbs")
    assert q.unit == "LBR"
    assert q.dimension is Dimension.MASS
    kg = q.to("kg")
    assert kg.unit == "KGM"
    assert kg.value.quantize(Decimal("0.001")) == Decimal("1000.000")


def test_unit_metadata() -> None:
    assert unit("cbm").symbol == "m³"
    assert unit("MT").name == "tonne (metric ton)"
