"""Exact quantities across units (ADR 0139 §2, ADR 0140): conversions that would need rounding are
refused, never rounded; tolerance arithmetic is exact; the expiry state follows the calendar."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.buying_constants import ExpiryState
from app.services.buying.quantities import (
    QuantityError,
    convert_exact,
    exact4,
    expiry_state,
    with_tolerance,
)
from app.services.product_units import UnitConverter, UnitFacts

D = Decimal
REF = {
    "KGM": UnitFacts("KGM", "weight", D(1)),
    "GRM": UnitFacts("GRM", "weight", D("0.001")),
    "TNE": UnitFacts("TNE", "weight", D(1000)),
    "LBR": UnitFacts("LBR", "weight", D("0.45359237")),
    "C62": UnitFacts("C62", "count", D(1)),
    "XBG": UnitFacts("XBG", "packaging", None),
    "XDR": UnitFacts("XDR", "packaging", None),
}
# A product sold in kilograms, packed in 25 kg bags and 30 kg drums.
KG = UnitConverter("KGM", {"XBG": D(25), "XDR": D(30)}, REF)


@pytest.mark.parametrize(
    ("qty", "src", "dst", "expected"),
    [
        ("1000", "KGM", "KGM", "1000"),
        ("2", "TNE", "KGM", "2000"),
        ("40", "XBG", "KGM", "1000"),
        ("1000", "KGM", "XBG", "40"),
        ("1", "KGM", "XBG", "0.04"),
        ("2", "TNE", "XBG", "80"),
        ("1.5", "TNE", "XDR", "50"),
        ("1", "GRM", "KGM", "0.001"),
        ("0.1", "GRM", "KGM", "0.0001"),
        ("12.3456", "KGM", "KGM", "12.3456"),
    ],
)
def test_converts_exactly(qty: str, src: str, dst: str, expected: str) -> None:
    assert convert_exact(D(qty), src, dst, KG) == D(expected)


@pytest.mark.parametrize(
    ("qty", "src", "dst"),
    [
        # 1 kg is 1/30 of a drum: a repeating decimal.
        ("1", "KGM", "XDR"),
        # 0.01 g is 0.00001 kg: five decimals.
        ("0.01", "GRM", "KGM"),
        # A pound is 0.45359237 kg: eight decimals.
        ("1", "LBR", "KGM"),
        # More than four decimals typed in the target unit itself.
        ("1.23456", "KGM", "KGM"),
    ],
)
def test_refuses_what_would_need_rounding(qty: str, src: str, dst: str) -> None:
    with pytest.raises(QuantityError) as err:
        convert_exact(D(qty), src, dst, KG)
    assert err.value.code == "quantity_not_exact"


@pytest.mark.parametrize(("src", "dst"), [("C62", "KGM"), ("KGM", "MTR"), ("XBG", "C62")])
def test_refuses_units_that_dont_convert(src: str, dst: str) -> None:
    with pytest.raises(QuantityError) as err:
        convert_exact(D(1), src, dst, KG)
    assert err.value.code == "unit_not_convertible"
    assert err.value.details == {"from_unit": src, "to_unit": dst}


def test_refuses_a_result_too_large_to_store() -> None:
    with pytest.raises(QuantityError) as err:
        convert_exact(D("99999999999999"), "TNE", "KGM", KG)
    assert err.value.code == "quantity_not_exact"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", "1.0000"), ("0.0001", "0.0001"), ("0.00001", None), ("1E+3", "1000.0000")],
)
def test_exact4(value: str, expected: str | None) -> None:
    result = exact4(D(value))
    assert result == (D(expected) if expected is not None else None)


def test_exact4_refuses_infinity() -> None:
    assert exact4(D("Infinity")) is None


@pytest.mark.parametrize(
    ("base", "pct", "expected"),
    [("100", "0", "100"), ("100", "5", "105"), ("1000", "0.5", "1005"), ("0", "50", "0")],
)
def test_with_tolerance_is_exact(base: str, pct: str, expected: str) -> None:
    assert with_tolerance(D(base), D(pct)) == D(expected)


TODAY = date(2026, 12, 2)


@pytest.mark.parametrize(
    ("expires_on", "alert_days", "state"),
    [
        (None, 30, ExpiryState.NO_EXPIRY),
        (date(2027, 6, 1), 30, ExpiryState.OK),
        (date(2027, 1, 1), 30, ExpiryState.EXPIRING),
        (date(2027, 1, 2), 30, ExpiryState.OK),
        # Usable through its expiry date.
        (TODAY, 30, ExpiryState.EXPIRING),
        (date(2026, 12, 1), 30, ExpiryState.EXPIRED),
        (TODAY, 0, ExpiryState.EXPIRING),
        (date(2026, 12, 3), 0, ExpiryState.OK),
    ],
)
def test_expiry_state(expires_on: date | None, alert_days: int, state: ExpiryState) -> None:
    assert expiry_state(expires_on, TODAY, alert_days) is state
