"""ISO 3166-1 and ISO 4217 tables and validators."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.validators.codes import ValidationCode
from app.validators.data.iso3166 import COUNTRIES
from app.validators.data.iso4217 import CURRENCIES
from app.validators.iso import (
    BY_ALPHA2,
    country,
    is_country,
    minor_units,
    validate_alpha3,
    validate_amount_precision,
    validate_country,
    validate_currency,
)


def test_table_sizes_and_uniqueness() -> None:
    assert len(COUNTRIES) == 249
    assert len({c.alpha2 for c in COUNTRIES}) == 249
    assert len({c.alpha3 for c in COUNTRIES}) == 249
    assert len({c.numeric for c in COUNTRIES}) == 249
    assert len({c.code for c in CURRENCIES}) == len(CURRENCIES) > 170


@pytest.mark.parametrize("c", COUNTRIES, ids=lambda c: c.alpha2)
def test_every_country_round_trips(c: object) -> None:
    alpha2, alpha3 = c.alpha2, c.alpha3  # type: ignore[attr-defined]
    assert validate_country(alpha2).value == alpha2
    assert validate_country(alpha3.lower()).value == alpha2
    assert validate_alpha3(alpha3).value == alpha3
    assert is_country(alpha2)


@pytest.mark.parametrize(
    ("code", "alpha2", "name"),
    [
        ("IN", "IN", "India"),
        ("ARE", "AE", "United Arab Emirates"),
        ("deu", "DE", "Germany"),
        (" us ", "US", "United States"),
        ("MAR", "MA", "Morocco"),
    ],
)
def test_known_countries(code: str, alpha2: str, name: str) -> None:
    found = country(code)
    assert found is not None
    assert found.alpha2 == alpha2
    assert found.name == name


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("X", ValidationCode.COUNTRY_FORMAT),
        ("INDI", ValidationCode.COUNTRY_FORMAT),
        ("I1", ValidationCode.COUNTRY_FORMAT),
        ("ÄB", ValidationCode.COUNTRY_FORMAT),
        ("XK", ValidationCode.COUNTRY_UNKNOWN),
        ("UK", ValidationCode.COUNTRY_UNKNOWN),
        ("EU", ValidationCode.COUNTRY_UNKNOWN),
        ("ZZZ", ValidationCode.COUNTRY_UNKNOWN),
    ],
)
def test_invalid_countries(raw: str, code: ValidationCode) -> None:
    assert validate_country(raw).code is code


@pytest.mark.parametrize(
    ("raw", "code"),
    [("IN", ValidationCode.COUNTRY_FORMAT), ("ZZZ", ValidationCode.COUNTRY_UNKNOWN)],
)
def test_invalid_alpha3(raw: str, code: ValidationCode) -> None:
    assert validate_alpha3(raw).code is code


def test_greece_is_gr_in_iso() -> None:
    assert BY_ALPHA2["GR"].alpha3 == "GRC"
    assert not is_country("EL")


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
        ("ISK", 0),
        ("KWD", 3),
        ("BHD", 3),
        ("OMR", 3),
        ("JOD", 3),
        ("TND", 3),
        ("CLF", 4),
        ("XAU", None),
        ("XXX", None),
        ("NOPE", None),
    ],
)
def test_minor_units(code: str, digits: int | None) -> None:
    assert minor_units(code) == digits


@pytest.mark.parametrize("cur", [c for c in CURRENCIES if c.minor_units is not None])
def test_every_tradable_currency_validates(cur: object) -> None:
    code = cur.code  # type: ignore[attr-defined]
    assert validate_currency(code.lower()).value == code


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("US", ValidationCode.CURRENCY_FORMAT),
        ("US$", ValidationCode.CURRENCY_FORMAT),
        ("RS.", ValidationCode.CURRENCY_FORMAT),
        ("BGN", ValidationCode.CURRENCY_UNKNOWN),  # withdrawn: Bulgaria joined the euro in 2026
        ("HRK", ValidationCode.CURRENCY_UNKNOWN),
        ("ABC", ValidationCode.CURRENCY_UNKNOWN),
        ("XAU", ValidationCode.CURRENCY_NOT_TRADABLE),
        ("XDR", ValidationCode.CURRENCY_NOT_TRADABLE),
        ("XXX", ValidationCode.CURRENCY_NOT_TRADABLE),
    ],
)
def test_invalid_currencies(raw: str, code: ValidationCode) -> None:
    assert validate_currency(raw).code is code


def test_non_tradable_allowed_when_asked() -> None:
    assert validate_currency("XAU", tradable=False).ok


@pytest.mark.parametrize(
    ("amount", "cur", "ok"),
    [
        ("10.50", "USD", True),
        ("10.500", "USD", True),
        ("10.505", "USD", False),
        ("1000", "JPY", True),
        ("1000.0", "JPY", True),
        ("1000.5", "JPY", False),
        ("1.234", "KWD", True),
        ("1.2345", "KWD", False),
        ("0.0001", "CLF", True),
        ("-3.25", "EUR", True),
    ],
)
def test_amount_precision(amount: str, cur: str, ok: bool) -> None:
    r = validate_amount_precision(Decimal(amount), cur)
    assert r.ok is ok
    if not ok:
        assert r.code is ValidationCode.CURRENCY_PRECISION


def test_amount_precision_with_bad_currency() -> None:
    assert validate_amount_precision(Decimal(1), "XAU").code is ValidationCode.CURRENCY_NOT_TRADABLE
