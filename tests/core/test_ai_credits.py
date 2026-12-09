"""AI credits, pure rules (ADR 0702): the rate card, rounding, the never-negative debit, states."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.core.ai_credits import (
    DEFAULT_RATES,
    CreditState,
    apply_debit,
    credit_state,
    debit_for,
    percent_left,
    request_reference,
)
from app.core.ai_usage import Meter

D = Decimal


def test_default_rates_cover_every_meter() -> None:
    assert set(DEFAULT_RATES) == set(Meter)
    assert all(rate >= 0 for rate in DEFAULT_RATES.values())
    assert DEFAULT_RATES[Meter.TRACKED_CONTAINERS] == D(20)
    assert DEFAULT_RATES[Meter.MESSAGES_ANALYSED] == D("0.5")


@pytest.mark.parametrize(
    ("quantity", "rate", "expected"),
    [
        (D(3), D(1), D("3.0000")),
        (D("0.3"), D(1), D("0.3000")),
        (D(1), D("0.5"), D("0.5000")),
        (D(1), D("0.33333"), D("0.3334")),  # up, never down
        (D("0.1"), D("0.00001"), D("0.0001")),
        (D(5), D(0), D(0)),
    ],
)
def test_debit_rounds_up(quantity: Decimal, rate: Decimal, expected: Decimal) -> None:
    cost = debit_for(quantity, rate)
    assert cost == expected
    assert cost.as_tuple().exponent == -4


def test_apply_debit() -> None:
    assert apply_debit(D(10), D(3)) == (D(3), D(0), D(7))
    assert apply_debit(D("1.5"), D(2)) == (D("1.5"), D("0.5"), D(0))
    assert apply_debit(D(0), D(2)) == (D(0), D(2), D(0))
    assert apply_debit(D(2), D(2)) == (D(2), D(0), D(0))


def test_credit_state() -> None:
    assert credit_state(None, None) is CreditState.NOT_METERED
    assert credit_state(D(0), D(1500)) is CreditState.EXHAUSTED
    assert credit_state(D(300), D(1500)) is CreditState.LOW
    assert credit_state(D("300.0001"), D(1500)) is CreditState.OK
    assert credit_state(D(5), D(0)) is CreditState.OK


def test_percent_left() -> None:
    assert percent_left(D(300), D(1500)) == 20
    assert percent_left(D(299), D(1500)) == 19
    assert percent_left(D(1), D(0)) == 0


def test_request_reference() -> None:
    rid = uuid.UUID("0193c1d2-abcd-7000-8000-000000000000")
    assert request_reference(rid) == "CR-0193C1D2"
