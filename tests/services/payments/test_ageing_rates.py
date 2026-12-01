"""Which rate the ageing report converts a currency with (ADR 0103), and the conversion."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.core.payment_constants import FxRateSource
from app.services.payments.ageing import (
    REPORT_RATE_MAX_AGE_DAYS,
    RateRow,
    report_rate,
    to_base,
)

D = Decimal
TODAY = date(2026, 12, 1)


def row(
    base: str,
    quote: str,
    rate: str,
    *,
    on: date = TODAY,
    source: FxRateSource = FxRateSource.MANUAL,
) -> RateRow:
    return RateRow(uuid.uuid4(), base, quote, on, D(rate), source)


def test_direct_rate() -> None:
    r = row("USD", "INR", "84.50")
    found = report_rate([r], "USD", "INR", TODAY)
    assert found is not None
    assert (found.rate, found.inverse, found.fx_rate_id) == (D("84.50"), False, r.id)


def test_inverse_rate_is_one_over_the_rate() -> None:
    found = report_rate([row("INR", "USD", "0.0125")], "USD", "INR", TODAY)
    assert found is not None
    assert found.inverse
    assert found.rate == D("80.00000000")


def test_most_recent_wins_then_source_then_direct() -> None:
    old = row("USD", "INR", "80", on=TODAY - timedelta(days=3), source=FxRateSource.REFERENCE)
    new_manual = row("USD", "INR", "81")
    new_bank = row("USD", "INR", "82", source=FxRateSource.BANK)
    found = report_rate([old, new_manual, new_bank], "USD", "INR", TODAY)
    assert found is not None
    assert found.rate == D("82")
    inverse_ref = row("INR", "USD", "0.0125", source=FxRateSource.REFERENCE)
    direct_ref = row("USD", "INR", "79", source=FxRateSource.REFERENCE)
    found = report_rate([inverse_ref, direct_ref, new_bank], "USD", "INR", TODAY)
    assert found is not None
    assert (found.rate, found.inverse) == (D("79"), False)


def test_window_and_future_rates() -> None:
    edge = row("USD", "INR", "80", on=TODAY - timedelta(days=REPORT_RATE_MAX_AGE_DAYS))
    assert report_rate([edge], "USD", "INR", TODAY) is not None
    stale = row("USD", "INR", "80", on=TODAY - timedelta(days=REPORT_RATE_MAX_AGE_DAYS + 1))
    future = row("USD", "INR", "80", on=TODAY + timedelta(days=1))
    assert report_rate([stale, future], "USD", "INR", TODAY) is None


def test_source_filter() -> None:
    rows = [row("USD", "INR", "80", source=FxRateSource.BANK)]
    assert report_rate(rows, "USD", "INR", TODAY, source=FxRateSource.REFERENCE) is None
    assert report_rate(rows, "USD", "INR", TODAY, source=FxRateSource.BANK) is not None


def test_unrelated_pairs_ignored() -> None:
    assert report_rate([row("EUR", "INR", "90")], "USD", "INR", TODAY) is None


@pytest.mark.parametrize(
    ("amount", "currency", "rate", "expected"),
    [
        (D("12450.00"), "USD", D("84.12345678"), D("1047337.04")),
        (D("0.01"), "USD", D("84.5"), D("0.85")),
        (D("0.005"), "USD", D("1"), D("0.01")),  # half up, once
        (D("1500"), "JPY", D("0.56"), D("840.00")),
        (D("100"), "INR", D("1"), D("100")),  # the base currency is not converted
    ],
)
def test_to_base_rounds_once(
    amount: Decimal, currency: str, rate: Decimal, expected: Decimal
) -> None:
    found = (
        None
        if currency == "INR"
        else report_rate([row(currency, "INR", str(rate))], currency, "INR", TODAY)
    )
    assert to_base(amount, currency, "INR", found) == expected


def test_to_base_without_a_rate() -> None:
    assert to_base(D("10"), "USD", "INR", None) is None
