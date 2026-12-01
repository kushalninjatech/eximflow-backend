"""ISO 4217 minor units from the reference CSV."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.currency import (
    UnknownCurrencyError,
    is_known,
    minor_units,
    quantum,
    tradeable_codes,
)


@pytest.mark.parametrize(
    ("code", "digits"),
    [
        ("USD", 2),
        ("EUR", 2),
        ("INR", 2),
        ("AED", 2),
        ("JPY", 0),
        ("KRW", 0),
        ("VND", 0),
        ("KWD", 3),
        ("BHD", 3),
        ("OMR", 3),
        ("TND", 3),
        ("CLF", 4),
    ],
)
def test_minor_units(code: str, digits: int) -> None:
    assert minor_units(code) == digits
    assert quantum(code) == Decimal(1).scaleb(-digits)


def test_quantum_values() -> None:
    assert quantum("JPY") == Decimal("1")
    assert quantum("USD") == Decimal("0.01")
    assert quantum("KWD") == Decimal("0.001")


@pytest.mark.parametrize("code", ["XAU", "XDR", "XXX", "XTS"])
def test_codes_without_a_minor_unit_are_not_money(code: str) -> None:
    assert is_known(code)
    assert code not in tradeable_codes()
    with pytest.raises(UnknownCurrencyError):
        minor_units(code)


@pytest.mark.parametrize("code", ["ABC", "usd", "", "EURO"])
def test_unknown_codes(code: str) -> None:
    assert not is_known(code)
    with pytest.raises(UnknownCurrencyError):
        minor_units(code)


def test_tradeable_codes_cover_the_majors() -> None:
    codes = tradeable_codes()
    assert {"USD", "EUR", "GBP", "CNY", "INR", "AED", "JPY", "KWD"} <= codes
    assert len(codes) > 150
