"""Realised FX gain or loss of one allocation (ADR 0123): exact Decimal arithmetic, one rounding
per base figure, the rate each side uses, and the advance rule (no gain or loss)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.core.money_constants import FxRateBasis, RealisedFxKind, RealisedFxStatus
from app.core.payment_constants import FxRateSource
from app.services.payments.ageing import RateRow
from app.services.payments.realised_fx import (
    BaseRate,
    FxResult,
    StoredRate,
    booked_rate,
    has_fx,
    realise,
    realised_rate,
    table_rate,
    to_base,
    totals,
    unit_rate,
)

D = Decimal
ON = date(2026, 11, 2)
NO_STORED = StoredRate(None, None, None, None, None)


def rate(currency: str, base: str, value: str, on: date = ON) -> BaseRate:
    return BaseRate(currency, base, D(value), on, FxRateBasis.RATE_TABLE, FxRateSource.MANUAL)


def row(
    base: str, quote: str, value: str, on: date, source: FxRateSource = FxRateSource.MANUAL
) -> RateRow:
    return RateRow(uuid.uuid4(), base, quote, on, D(value), source)


@pytest.mark.parametrize(
    ("invoice", "payment", "base", "expected"),
    [
        ("USD", "USD", "USD", False),
        ("USD", "USD", "INR", True),
        ("INR", "USD", "INR", True),
        ("USD", "INR", "INR", True),
        ("EUR", "USD", "INR", True),
    ],
)
def test_fx_applies_unless_everything_is_the_base_currency(
    invoice: str, payment: str, base: str, expected: bool
) -> None:
    assert has_fx(invoice, payment, base) is expected


@pytest.mark.parametrize(
    (
        "invoice_ccy",
        "invoice_amount",
        "booked",
        "payment_ccy",
        "amount",
        "realised",
        "base",
        "gain",
    ),
    [
        # USD invoice booked at 83.10, paid in USD at 84.25: a gain of 1.15 per dollar.
        ("USD", "10000.00", "83.10", "USD", "10000.00", "84.25", "INR", "11500.00"),
        # The rupee strengthened: a loss.
        ("USD", "10000.00", "83.10", "USD", "10000.00", "82.40", "INR", "-7000.00"),
        # Same rate both sides: nothing.
        ("USD", "1234.56", "83.10", "USD", "1234.56", "83.10", "INR", "0.00"),
        # Rounding once per side, half up, to the base's minor unit (paise).
        ("USD", "0.01", "83.105", "USD", "0.01", "83.115", "INR", "0.00"),
        ("USD", "1.00", "83.105", "USD", "1.00", "83.115", "INR", "0.01"),
        # Invoice in the base currency, paid in USD converted at the allocation's cross rate.
        ("INR", "84250.00", "1", "USD", "1000.00", "84.30", "INR", "50.00"),
        # Paid in the base currency: the realised side is the amount itself.
        ("EUR", "1000.00", "90.50", "INR", "91000.00", "1", "INR", "500.00"),
        # Cross currency: EUR invoice settled by USD at a cross rate; both sides to INR.
        ("EUR", "920.00", "90.10", "USD", "1000.00", "83.20", "INR", "308.00"),
        # A base without minor units (JPY): yen are whole.
        ("USD", "100.00", "149.50", "USD", "100.00", "150.25", "JPY", "75"),
        # Each side rounds on its own: 49.335 -> 49 and 49.5825 -> 50.
        ("USD", "0.33", "149.50", "USD", "0.33", "150.25", "JPY", "1"),
        # Three-decimal base (KWD).
        ("USD", "100.00", "0.3071", "USD", "100.00", "0.3078", "KWD", "0.070"),
    ],
)
def test_gain_is_realised_minus_booked_in_the_base_currency(
    invoice_ccy: str,
    invoice_amount: str,
    booked: str,
    payment_ccy: str,
    amount: str,
    realised: str,
    base: str,
    gain: str,
) -> None:
    result = realise(
        kind=RealisedFxKind.RECEIPT,
        invoice_amount=D(invoice_amount),
        invoice_currency=invoice_ccy,
        amount=D(amount),
        payment_currency=payment_ccy,
        base=base,
        booked=unit_rate(base, ON) if invoice_ccy == base else rate(invoice_ccy, base, booked),
        realised=unit_rate(base, ON) if payment_ccy == base else rate(payment_ccy, base, realised),
    )
    assert result.status is RealisedFxStatus.COMPUTED
    assert result.gain == D(gain)
    assert str(result.gain) == gain  # exact, at the base currency's scale
    assert result.realised_base is not None
    assert result.booked_base is not None
    assert result.gain == result.realised_base - result.booked_base


def test_a_missing_booked_rate_leaves_the_gain_empty() -> None:
    result = realise(
        kind=RealisedFxKind.RECEIPT,
        invoice_amount=D("100.00"),
        invoice_currency="USD",
        amount=D("100.00"),
        payment_currency="USD",
        base="INR",
        booked=None,
        realised=rate("USD", "INR", "84"),
    )
    assert result == FxResult(None, D("8400.00"), None, RealisedFxStatus.BOOKED_RATE_MISSING)


def test_a_missing_realised_rate_leaves_the_gain_empty() -> None:
    result = realise(
        kind=RealisedFxKind.RECEIPT,
        invoice_amount=D("100.00"),
        invoice_currency="USD",
        amount=D("100.00"),
        payment_currency="USD",
        base="INR",
        booked=rate("USD", "INR", "83"),
        realised=None,
    )
    assert result == FxResult(D("8300.00"), None, None, RealisedFxStatus.REALISED_RATE_MISSING)


@pytest.mark.parametrize("realised", [None, rate("USD", "INR", "84.25")])
def test_an_applied_advance_has_no_gain_or_loss(realised: BaseRate | None) -> None:
    result = realise(
        kind=RealisedFxKind.ADVANCE,
        invoice_amount=D("3000.00"),
        invoice_currency="USD",
        amount=D("3000.00"),
        payment_currency="USD",
        base="INR",
        booked=None,
        realised=realised,
    )
    assert result.status is RealisedFxStatus.COMPUTED
    assert result.gain == D("0.00")
    expected = None if realised is None else D("252750.00")
    assert result.booked_base == result.realised_base == expected


def test_floats_are_refused() -> None:
    with pytest.raises(TypeError):
        realise(
            kind=RealisedFxKind.RECEIPT,
            invoice_amount=100.0,  # type: ignore[arg-type]
            invoice_currency="USD",
            amount=D("100"),
            payment_currency="USD",
            base="INR",
            booked=rate("USD", "INR", "83"),
            realised=rate("USD", "INR", "84"),
        )


def test_to_base_rounds_once_and_keeps_base_amounts() -> None:
    assert to_base(D("10.005"), "INR", "INR", unit_rate("INR", ON)) == D("10.01")
    assert to_base(D("1.00"), "USD", "INR", rate("USD", "INR", "83.125")) == D("83.13")


def test_totals_add_gains_and_losses_and_count_the_missing() -> None:
    results = [
        FxResult(D("1"), D("3"), D("2.00"), RealisedFxStatus.COMPUTED),
        FxResult(D("5"), D("4"), D("-1.25"), RealisedFxStatus.COMPUTED),
        FxResult(D("5"), D("5"), D("0.00"), RealisedFxStatus.COMPUTED),
        FxResult(None, D("5"), None, RealisedFxStatus.BOOKED_RATE_MISSING),
    ]
    t = totals(results, "INR")
    assert (t.gains, t.losses, t.net, t.count, t.missing) == (
        D("2.00"),
        D("1.25"),
        D("0.75"),
        4,
        1,
    )


def test_totals_of_nothing_are_zero_at_the_base_scale() -> None:
    t = totals([], "JPY")
    assert (str(t.net), t.count, t.missing) == ("0", 0, 0)


# ---------------------------------------------------------------- which rate each side uses


def test_booked_rate_is_one_in_the_base_currency() -> None:
    found = booked_rate(currency="INR", issue_date=ON, base="INR", stored=NO_STORED, rows=[])
    assert found is not None
    assert (found.rate, found.basis) == (D(1), FxRateBasis.BASE)


def test_booked_rate_prefers_the_copy_taken_at_issue() -> None:
    stored = StoredRate(D("83.10"), date(2026, 10, 30), "bank", uuid.uuid4(), "INR")
    later = [row("USD", "INR", "90", ON)]
    found = booked_rate(currency="USD", issue_date=ON, base="INR", stored=stored, rows=later)
    assert found is not None
    assert (found.rate, found.basis, found.source) == (
        D("83.10"),
        FxRateBasis.STORED,
        FxRateSource.BANK,
    )


def test_a_copy_in_another_base_is_ignored_and_the_rate_looked_up() -> None:
    stored = StoredRate(D("0.92"), ON, "manual", uuid.uuid4(), "EUR")
    found = booked_rate(
        currency="USD", issue_date=ON, base="INR", stored=stored, rows=[row("USD", "INR", "83", ON)]
    )
    assert found is not None
    assert (found.rate, found.basis) == (D("83"), FxRateBasis.RATE_TABLE)


def test_booked_rate_uses_the_inverse_pair_and_is_none_without_a_rate() -> None:
    inverse = booked_rate(
        currency="USD",
        issue_date=ON,
        base="INR",
        stored=NO_STORED,
        rows=[row("INR", "USD", "0.0125", ON)],
    )
    assert inverse is not None
    assert (inverse.rate, inverse.inverse) == (D("80.00000000"), True)
    assert booked_rate(currency="USD", issue_date=ON, base="INR", stored=NO_STORED, rows=[]) is None


def test_booked_rate_ignores_rates_older_than_31_days_and_after_the_date() -> None:
    rows = [row("USD", "INR", "80", date(2026, 9, 30)), row("USD", "INR", "85", date(2026, 11, 3))]
    assert (
        booked_rate(currency="USD", issue_date=ON, base="INR", stored=NO_STORED, rows=rows) is None
    )


def test_realised_rate_prefers_the_banks_conversion_into_the_base() -> None:
    found = realised_rate(
        currency="USD",
        value_date=ON,
        base="INR",
        converted_currency="INR",
        converted_rate=D("84.31"),
        converted_on=date(2026, 11, 1),
        rows=[row("USD", "INR", "84", ON)],
    )
    assert found is not None
    assert (found.rate, found.rate_date, found.basis) == (
        D("84.31"),
        date(2026, 11, 1),
        FxRateBasis.BANK_CONVERSION,
    )


def test_a_conversion_into_another_currency_falls_back_to_the_rate_table() -> None:
    found = realised_rate(
        currency="USD",
        value_date=ON,
        base="INR",
        converted_currency="EUR",
        converted_rate=D("0.92"),
        converted_on=ON,
        rows=[row("USD", "INR", "84", ON, FxRateSource.REFERENCE)],
    )
    assert found is not None
    assert (found.rate, found.basis, found.source) == (
        D("84"),
        FxRateBasis.RATE_TABLE,
        FxRateSource.REFERENCE,
    )


def test_realised_rate_in_the_base_is_one_and_none_without_any() -> None:
    base = realised_rate(
        currency="INR",
        value_date=ON,
        base="INR",
        converted_currency=None,
        converted_rate=None,
        converted_on=None,
        rows=[],
    )
    assert base == unit_rate("INR", ON)
    missing = realised_rate(
        currency="USD",
        value_date=ON,
        base="INR",
        converted_currency=None,
        converted_rate=None,
        converted_on=None,
        rows=[],
    )
    assert missing is None


def test_table_rate_prefers_reference_over_bank_over_manual_on_one_date() -> None:
    rows = [
        row("USD", "INR", "84.00", ON, FxRateSource.MANUAL),
        row("USD", "INR", "84.10", ON, FxRateSource.REFERENCE),
        row("USD", "INR", "84.05", ON, FxRateSource.BANK),
    ]
    found = table_rate(rows, "USD", "INR", ON)
    assert found is not None
    assert (found.rate, found.source) == (D("84.10"), FxRateSource.REFERENCE)
