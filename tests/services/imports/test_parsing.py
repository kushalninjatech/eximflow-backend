"""Cell parsers of the open-balance import kinds (ADR 0112 §5): dates day first, numbers whose
decimal mark is never guessed, money to the currency's minor unit, quantity breaks, container
numbers and choice words."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.services.imports.parsing import (
    ParseError,
    parse_amount,
    parse_breaks,
    parse_choice,
    parse_containers,
    parse_date,
    parse_decimal,
    parse_percent,
    parse_words,
)


def code_of(fn, *args):  # type: ignore[no-untyped-def]
    with pytest.raises(ParseError) as exc:
        fn(*args)
    return exc.value.code


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-11-30", date(2026, 11, 30)),
        ("2026-11-30T10:15:00", date(2026, 11, 30)),
        ("2026-11-30 10:15:00", date(2026, 11, 30)),
        ("30/11/2026", date(2026, 11, 30)),
        ("30-11-2026", date(2026, 11, 30)),
        ("30.11.2026", date(2026, 11, 30)),
        ("1/2/2026", date(2026, 2, 1)),  # day first
        ("05/06/26", date(2026, 6, 5)),
        ("30 Nov 2026", date(2026, 11, 30)),
        ("30-Nov-2026", date(2026, 11, 30)),
        ("30-nov-26", date(2026, 11, 30)),
        ("Nov 30, 2026", date(2026, 11, 30)),
        ("November 30 2026", date(2026, 11, 30)),
        ("30 September 2026", date(2026, 9, 30)),
        ("2026/11/30", date(2026, 11, 30)),
        (" 30/11/2026 ", date(2026, 11, 30)),
    ],
)
def test_dates_are_read_day_first(text: str, expected: date) -> None:
    assert parse_date(text) == expected


@pytest.mark.parametrize("text", ["11/30/2026", "12/31/26"])
def test_month_first_dates_are_refused_not_swapped(text: str) -> None:
    assert code_of(parse_date, text) == "date_month_first"


@pytest.mark.parametrize("text", ["31/02/2026", "tomorrow", "2026-13-01", "30/11", "", "45000"])
def test_impossible_or_unreadable_dates(text: str) -> None:
    assert code_of(parse_date, text) == "date_invalid"


# ---------------------------------------------------------------- numbers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1250", "1250"),
        ("1250.5", "1250.5"),
        ("1,250.50", "1250.50"),
        ("1,25,000.00", "125000.00"),  # Indian grouping
        ("1.250,50", "1250.50"),
        ("1 250,5", "1250.5"),
        ("1'250.50", "1250.50"),
        ("12,5", "12.5"),
        ("0,125", "0.125"),
        ("1250,500", "1250.500"),
        ("USD 1,250.00", "1250.00"),
        ("$1,250.00", "1250.00"),
        ("1250 EUR", "1250"),
        ("₹1,25,000", "125000"),
        ("-3.5", "-3.5"),
        ("12.500", "12.500"),  # a point is always the decimal mark
        ("1.250.000", "1250000"),
    ],
)
def test_decimal_marks(text: str, expected: str) -> None:
    assert parse_decimal(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["12,500", "1,250", "-7,500", "$1,250"])
def test_a_lone_comma_before_three_digits_is_ambiguous(text: str) -> None:
    assert code_of(parse_decimal, text) == "number_ambiguous"


@pytest.mark.parametrize("text", ["abc", "1.2.3,4,5", "--1", "1-2", "", ",", "1e5"])
def test_not_numbers(text: str) -> None:
    assert code_of(parse_decimal, text) == "not_a_number"


def test_amounts_fit_the_currency_and_are_positive() -> None:
    assert parse_amount("1,250.50", "USD") == Decimal("1250.50")
    assert parse_amount("1250", "JPY") == Decimal("1250")
    assert code_of(parse_amount, "1250.5", "JPY") == "amount_precision"
    assert code_of(parse_amount, "10.005", "USD") == "amount_precision"
    assert parse_amount("10.125", "KWD") == Decimal("10.125")
    assert code_of(parse_amount, "0", "USD") == "not_positive"
    assert parse_amount("0", "USD", allow_zero=True) == Decimal(0)
    assert code_of(parse_amount, "-5", "USD", True) == "not_positive"
    assert code_of(parse_amount, "99999999999999999", "USD") == "out_of_range"


def test_percent() -> None:
    assert parse_percent("10") == Decimal(10)
    assert parse_percent("7.5%") == Decimal("7.5")
    assert code_of(parse_percent, "101") == "out_of_range"
    assert code_of(parse_percent, "-1") == "out_of_range"


# ---------------------------------------------------------------- breaks, containers, words


def test_breaks() -> None:
    assert parse_breaks("100=9.50; 500=9.00") == [
        (Decimal(100), Decimal("9.50")),
        (Decimal(500), Decimal("9.00")),
    ]
    assert parse_breaks("500: 9; 100 : 9.5") == [
        (Decimal(100), Decimal("9.5")),
        (Decimal(500), Decimal(9)),
    ]
    assert parse_breaks("1000 @ 8.75") == [(Decimal(1000), Decimal("8.75"))]


@pytest.mark.parametrize("text", ["100", "100=abc", "=9", "100=9;100=8", "0=9", "100=-1"])
def test_bad_breaks(text: str) -> None:
    assert code_of(parse_breaks, text) == "breaks_invalid"


def test_too_many_breaks() -> None:
    text = "; ".join(f"{n}=1" for n in range(1, 23))
    assert code_of(parse_breaks, text) == "breaks_invalid"


def test_containers() -> None:
    assert parse_containers("MSCU1234566, cmau 765432 7") == ["MSCU1234566", "CMAU7654327"]
    assert parse_containers("MSCU1234566 / MSCU1234566") == ["MSCU1234566"]
    assert code_of(parse_containers, "MSCU1234567") == "container_invalid"


def test_choice_words() -> None:
    words = {"sea": "sea", "ocean": "sea", "air": "air"}
    assert parse_choice("Ocean", words) == "sea"
    assert parse_choice("  AIR ", words) == "air"
    assert code_of(parse_choice, "truck", words) == "choice_unknown"


def test_words_normalise() -> None:
    assert parse_words("Cargo-Ready") == "cargo ready"
    assert parse_words("  E-BRC   filed ") == "e brc filed"
