"""English amount in words (ticket #311, ADR 0358): deterministic, exact, other languages say so."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.compose.formatting import currency_digits, round_money
from app.services.compose.layout import amount_in_words

_NUMBER = {
    "ZERO": 0, "ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5, "SIX": 6, "SEVEN": 7,
    "EIGHT": 8, "NINE": 9, "TEN": 10, "ELEVEN": 11, "TWELVE": 12, "THIRTEEN": 13,
    "FOURTEEN": 14, "FIFTEEN": 15, "SIXTEEN": 16, "SEVENTEEN": 17, "EIGHTEEN": 18,
    "NINETEEN": 19, "TWENTY": 20, "THIRTY": 30, "FORTY": 40, "FIFTY": 50, "SIXTY": 60,
    "SEVENTY": 70, "EIGHTY": 80, "NINETY": 90,
}  # fmt: skip
_SCALES = {"THOUSAND": 10**3, "MILLION": 10**6, "BILLION": 10**9, "TRILLION": 10**12}


def parse(words: str) -> int:
    """An independent reader of the words back to a number (the property's oracle)."""
    total = current = 0
    for word in words.split():
        if word == "HUNDRED":
            current *= 100
        elif word in _SCALES:
            total += current * _SCALES[word]
            current = 0
        else:
            current += sum(_NUMBER[p] for p in word.split("-"))
    return total + current


_MAJOR = {"USD": "US DOLLARS", "EUR": "EUROS", "GBP": "POUNDS STERLING", "AED": "UAE DIRHAMS"}
_MINOR = {"USD": "CENTS", "EUR": "CENTS", "GBP": "PENCE", "AED": "FILS", "INR": "PAISE"}
_MAJOR["INR"] = "INDIAN RUPEES"


def read_back(text: str, currency: str) -> Decimal:
    """The amount the words say: the currency's names stripped, each part read independently."""
    body = text.removeprefix(_MAJOR[currency] + " ").removesuffix(" ONLY")
    whole, _, rest = body.partition(f" AND {_MINOR[currency]} ")
    assert rest, text
    return Decimal(parse(whole)) + Decimal(parse(rest)).scaleb(-2)


@pytest.mark.parametrize(
    ("amount", "currency", "words"),
    [
        ("104000.50", "USD", "US DOLLARS ONE HUNDRED FOUR THOUSAND AND CENTS FIFTY ONLY"),
        ("0", "USD", "US DOLLARS ZERO AND CENTS ZERO ONLY"),
        ("0.01", "USD", "US DOLLARS ZERO AND CENTS ONE ONLY"),
        ("1000000.45", "EUR", "EUROS ONE MILLION AND CENTS FORTY-FIVE ONLY"),
        ("12.345", "USD", "US DOLLARS TWELVE AND CENTS THIRTY-FIVE ONLY"),  # half up
        ("1234", "JPY", "JAPANESE YEN ONE THOUSAND TWO HUNDRED THIRTY-FOUR ONLY"),  # no minor unit
        ("1.5", "KWD", "KUWAITI DINAR ONE AND MINOR UNITS FIVE HUNDRED ONLY"),
        ("1000000000000.99", "USD", "US DOLLARS ONE TRILLION AND CENTS NINETY-NINE ONLY"),
    ],
)
def test_ac6_known_amounts(amount: str, currency: str, words: str) -> None:
    assert amount_in_words(Decimal(amount), currency) == words


@given(
    cents=st.integers(min_value=0, max_value=10**12 * 100 + 99),
    currency=st.sampled_from(["USD", "EUR", "GBP", "AED", "INR"]),
)
def test_ac6_amount_in_words_property(cents: int, currency: str) -> None:
    amount = Decimal(cents).scaleb(-2)
    words = amount_in_words(amount, currency)
    assert words is not None
    assert words.endswith(" ONLY")
    assert " AND " in words  # the minor unit is always named
    assert read_back(words, currency) == amount  # the words say exactly the amount
    assert amount_in_words(amount, currency) == words  # deterministic


@given(amount=st.decimals(min_value=0, max_value=10**12, places=4))
def test_ac6_rounds_like_printed_amounts(amount: Decimal) -> None:
    words = amount_in_words(amount, "USD")
    assert words is not None
    assert read_back(words, "USD") == round_money(amount, "USD")
    assert currency_digits("USD") == 2


@pytest.mark.parametrize("language", ["es", "de", "ar", "fr-CA"])
def test_ac6_other_languages_have_no_words(language: str) -> None:
    assert amount_in_words(Decimal("10.00"), "USD", language) is None


@pytest.mark.parametrize("language", ["en", "en-GB", "EN"])
def test_ac6_english_locales(language: str) -> None:
    assert amount_in_words(Decimal("10"), "USD", language) == ("US DOLLARS TEN AND CENTS ZERO ONLY")


def test_negative_amounts_are_refused() -> None:
    with pytest.raises(ValueError, match="never negative"):
        amount_in_words(Decimal("-1"), "USD")
