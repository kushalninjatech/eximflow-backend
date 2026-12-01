"""Canonical printed forms (ADR 0052): money to the currency's minor unit, exact measures."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.services.compose import formatting as fmt


@pytest.mark.parametrize(
    ("amount", "currency", "printed"),
    [
        ("12345.6", "USD", "12,345.60"),
        ("12345.6", "EUR", "12,345.60"),
        ("12345.5", "JPY", "12,346"),
        ("1234.5675", "KWD", "1,234.568"),
        ("0", "USD", "0.00"),
        ("0.005", "USD", "0.01"),  # half up, once
        ("999999999.9999", "USD", "1,000,000,000.00"),
        ("5", "CLF", "5.0000"),
        ("100", "XXX", "100.00"),  # no minor unit known: two decimals
    ],
)
def test_money_prints_to_the_minor_unit(amount: str, currency: str, printed: str) -> None:
    assert fmt.money(Decimal(amount), currency) == printed


@pytest.mark.parametrize(
    ("text", "currency", "value"),
    [("12,345.60", "USD", "12345.60"), ("12,346", "JPY", "12346"), ("1.250", "KWD", "1.250")],
)
def test_parse_money_round_trips(text: str, currency: str, value: str) -> None:
    parsed = fmt.parse_money(text, currency)
    assert parsed == Decimal(value)
    assert fmt.money(parsed, currency) == text


@pytest.mark.parametrize(("text", "currency"), [("12.5", "USD"), ("12.00", "JPY"), ("abc", "USD")])
def test_parse_money_refuses_the_wrong_precision(text: str, currency: str) -> None:
    with pytest.raises(fmt.FormatError):
        fmt.parse_money(text, currency)


def test_floats_are_refused() -> None:
    with pytest.raises(TypeError):
        fmt.money(1.5, "USD")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        fmt.plain(2.0)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("value", "printed"),
    [
        ("1000.0000", "1000"),
        ("12.5000", "12.5"),
        ("0.0004", "0.0004"),
        ("1E+3", "1000"),
        ("0", "0"),
        ("17250.50", "17250.5"),
    ],
)
def test_plain_is_exact_without_trailing_zeros(value: str, printed: str) -> None:
    assert fmt.plain(Decimal(value)) == printed
    assert fmt.parse_plain(printed) == Decimal(value)


@pytest.mark.parametrize(
    ("value", "printed"), [("1.2500", "1.25"), ("980", "980.00"), ("0.1234", "0.1234")]
)
def test_unit_price_keeps_its_precision(value: str, printed: str) -> None:
    assert fmt.unit_price(Decimal(value)) == printed


def test_parse_plain_refuses_text() -> None:
    with pytest.raises(fmt.FormatError):
        fmt.parse_plain("twelve")


def test_dates_and_times() -> None:
    assert fmt.iso_date(date(2026, 12, 1)) == "2026-12-01"
    assert fmt.iso_date(datetime(2026, 12, 1, 23, 0, tzinfo=UTC)) == "2026-12-01"
    assert fmt.iso_date(None) == ""
    assert fmt.iso_datetime(datetime(2026, 12, 7, 12, 5, tzinfo=UTC)) == "2026-12-07 12:05 UTC"
    assert fmt.iso_datetime(None) == ""


def test_address_lines_and_country_names() -> None:
    lines = fmt.address_lines(
        line1="Industriestraße 7 ",
        line2=None,
        city="Hamburg",
        region=None,
        postal_code="20457",
        country_code="DE",
    )
    assert lines == ["Industriestraße 7", "20457 Hamburg", "GERMANY"]
    assert fmt.country_name("ZZ") == "ZZ"
    assert fmt.country_name(None) == ""
    assert fmt.currency_digits("JPY") == 0
