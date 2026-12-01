from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.money import CurrencyMismatchError, Money


def test_rejects_floats() -> None:
    with pytest.raises(ValidationError, match="floats"):
        Money(amount=0.1, currency="USD")  # type: ignore[arg-type]


def test_quantizes_to_numeric_18_4_half_even() -> None:
    assert Money.of("10.00005", "USD").amount == Decimal("10.0000")
    assert Money.of("10.00015", "USD").amount == Decimal("10.0002")
    with pytest.raises(ValidationError):
        Money.of("100000000000000", "USD")


def test_arithmetic_checks_currency() -> None:
    assert (Money.of("1.5", "EUR") + Money.of("2", "EUR")).amount == Decimal("3.5")
    with pytest.raises(CurrencyMismatchError):
        Money.of(1, "EUR") + Money.of(1, "USD")


def test_currency_must_be_iso_4217() -> None:
    with pytest.raises(ValidationError):
        Money.of(1, "usd")
