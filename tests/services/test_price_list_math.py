"""Price-list arithmetic (ADR 0083): bulk changes, rounding, currency conversion."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.pricing_constants import BulkUpdateMethod, RoundingMode
from app.services.price_list_math import adjust_price, convert_price, round_price

D = Decimal


@pytest.mark.parametrize(
    ("price", "step", "mode", "expected"),
    [
        (D("13.12505"), None, RoundingMode.HALF_UP, D("13.1251")),
        (D("13.12504"), None, RoundingMode.HALF_UP, D("13.1250")),
        (D("13.12501"), None, RoundingMode.UP, D("13.1251")),
        (D("13.12509"), None, RoundingMode.DOWN, D("13.1250")),
        (D("13.124"), D("0.05"), RoundingMode.HALF_UP, D("13.1000")),
        (D("13.125"), D("0.05"), RoundingMode.HALF_UP, D("13.1500")),
        (D("13.101"), D("0.05"), RoundingMode.UP, D("13.1500")),
        (D("13.149"), D("0.05"), RoundingMode.DOWN, D("13.1000")),
        (D("1234.5"), D("10"), RoundingMode.HALF_UP, D("1230.0000")),
        (D("1235"), D("10"), RoundingMode.HALF_UP, D("1240.0000")),
        (D("0.0347"), D("0.001"), RoundingMode.UP, D("0.0350")),
    ],
)
def test_round_price(
    price: Decimal, step: Decimal | None, mode: RoundingMode, expected: Decimal
) -> None:
    assert round_price(price, step=step, mode=mode) == expected


def test_step_must_be_positive() -> None:
    with pytest.raises(ValueError, match="step"):
        round_price(D(1), step=D(0))


@pytest.mark.parametrize(
    ("price", "method", "value", "expected"),
    [
        (D("12.50"), BulkUpdateMethod.PERCENT, D(5), D("13.1250")),
        (D("12.50"), BulkUpdateMethod.PERCENT, D(-10), D("11.2500")),
        (D("12.50"), BulkUpdateMethod.AMOUNT, D("0.75"), D("13.2500")),
        (D("12.50"), BulkUpdateMethod.AMOUNT, D("-12.50"), D("0.0000")),
        (D("0.0333"), BulkUpdateMethod.PERCENT, D("3.3"), D("0.0344")),
    ],
)
def test_adjust_price(
    price: Decimal, method: BulkUpdateMethod, value: Decimal, expected: Decimal
) -> None:
    assert adjust_price(price, method, value) == expected


def test_adjust_then_round_to_a_step() -> None:
    assert adjust_price(D("12.50"), BulkUpdateMethod.PERCENT, D(5), step=D("0.10")) == D("13.1000")
    assert adjust_price(
        D("12.50"), BulkUpdateMethod.PERCENT, D(5), step=D("0.10"), mode=RoundingMode.UP
    ) == D("13.2000")


def test_convert_price() -> None:
    assert convert_price(D("1.2500"), D("0.92")) == D("1.1500")
    assert convert_price(D("1.2500"), D("83.4567")) == D("104.3209")
    assert convert_price(D("1.2500"), D("83.4567"), step=D(1)) == D("104.0000")
    with pytest.raises(ValueError, match="rate"):
        convert_price(D(1), D(0))
