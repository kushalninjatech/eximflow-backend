"""ISO 3166-1 country codes and ISO 4217 currency codes (static tables in `data/`)."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from app.validators.codes import ValidationCode
from app.validators.data.iso3166 import COUNTRIES, Country
from app.validators.data.iso4217 import CURRENCIES, Currency
from app.validators.result import Result, failed, passed

BY_ALPHA2: Final[dict[str, Country]] = {c.alpha2: c for c in COUNTRIES}
BY_ALPHA3: Final[dict[str, Country]] = {c.alpha3: c for c in COUNTRIES}
BY_CURRENCY: Final[dict[str, Currency]] = {c.code: c for c in CURRENCIES}

# Codes used by banking systems that are not ISO 3166-1 assignments.
# XK: Kosovo (user-assigned, used by SWIFT and the IBAN registry).
NON_ISO_BANKING_COUNTRIES: Final[frozenset[str]] = frozenset({"XK"})


def _clean(raw: str) -> str:
    return raw.strip().upper()


def is_country(alpha2: str) -> bool:
    return alpha2 in BY_ALPHA2


def country(code: str) -> Country | None:
    """Look up by alpha-2 or alpha-3 (case-insensitive)."""
    c = _clean(code)
    return BY_ALPHA2.get(c) or BY_ALPHA3.get(c)


def validate_country(raw: str) -> Result[str]:
    """Accept alpha-2 or alpha-3; normalise to alpha-2."""
    c = _clean(raw)
    if not c:
        return failed(ValidationCode.REQUIRED, field="Country")
    if len(c) not in (2, 3) or not c.isascii() or not c.isalpha():
        return failed(ValidationCode.COUNTRY_FORMAT)
    found = country(c)
    if found is None:
        return failed(ValidationCode.COUNTRY_UNKNOWN, code=c)
    return passed(found.alpha2)


def validate_alpha3(raw: str) -> Result[str]:
    """Alpha-3 only; normalised upper-case."""
    c = _clean(raw)
    if len(c) != 3 or not c.isascii() or not c.isalpha():
        return failed(ValidationCode.COUNTRY_FORMAT)
    if c not in BY_ALPHA3:
        return failed(ValidationCode.COUNTRY_UNKNOWN, code=c)
    return passed(c)


def currency(code: str) -> Currency | None:
    return BY_CURRENCY.get(_clean(code))


def minor_units(code: str) -> int | None:
    """Decimal places for the currency (JPY 0, USD 2, KWD 3, CLF 4); None if N.A. or unknown."""
    found = currency(code)
    return None if found is None else found.minor_units


def validate_currency(raw: str, *, tradable: bool = True) -> Result[str]:
    """ISO 4217 alphabetic code. With `tradable`, refuse codes without minor units
    (precious metals, SDR, XXX, test code XTS), which can't be invoice currencies."""
    c = _clean(raw)
    if not c:
        return failed(ValidationCode.REQUIRED, field="Currency")
    if len(c) != 3 or not c.isascii() or not c.isalpha():
        return failed(ValidationCode.CURRENCY_FORMAT)
    found = BY_CURRENCY.get(c)
    if found is None:
        return failed(ValidationCode.CURRENCY_UNKNOWN, code=c)
    if tradable and found.minor_units is None:
        return failed(ValidationCode.CURRENCY_NOT_TRADABLE, c, code=c)
    return passed(c)


def validate_amount_precision(amount: Decimal, currency_code: str) -> Result[Decimal]:
    """An amount must not carry more decimals than the currency's minor unit
    (trailing zeros are fine: 10.500 USD is OK, 10.505 USD is not)."""
    cur = validate_currency(currency_code)
    if not cur.ok or cur.value is None:
        return Result(value=None, issues=cur.issues)
    digits = minor_units(cur.value)
    assert digits is not None  # tradable currencies always have minor units
    normalized = amount.normalize()
    exponent = normalized.as_tuple().exponent
    assert isinstance(exponent, int)  # finite Decimal
    if -exponent > digits:
        return failed(ValidationCode.CURRENCY_PRECISION, amount, currency=cur.value, digits=digits)
    return passed(amount)
