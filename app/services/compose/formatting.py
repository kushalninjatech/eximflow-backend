"""One canonical printed form per kind of value (ADR 0052).

Generated documents and the byte-for-byte agreement check print through these functions, so a
value means the same string everywhere. Money is rounded once, half up, to the currency's minor
unit (ADR 0023): amounts stored by pricing already fit, so printing never changes them. Unit prices
are never rounded. Quantities and measures print exactly as stored, without trailing zeros.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.validators.iso import country, minor_units

DEFAULT_MINOR_UNITS = 2


class FormatError(ValueError):
    """A printed value can't be read back (agreement check)."""


def currency_digits(currency: str) -> int:
    digits = minor_units(currency)
    return DEFAULT_MINOR_UNITS if digits is None else digits


def _require_decimal(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError("money and measures are Decimal, never float")
    return value


def round_money(amount: Decimal, currency: str) -> Decimal:
    exp = Decimal(1).scaleb(-currency_digits(currency))
    return _require_decimal(amount).quantize(exp, rounding=ROUND_HALF_UP)


def money(amount: Decimal, currency: str) -> str:
    """`12,345.60` (USD), `12,346` (JPY), `1,234.567` (KWD)."""
    digits = currency_digits(currency)
    return f"{round_money(amount, currency):,.{digits}f}"


def parse_money(text: str, currency: str) -> Decimal:
    """Read a printed amount back; it must carry exactly the currency's minor unit."""
    digits = currency_digits(currency)
    raw = text.strip().replace(",", "")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise FormatError(f"not an amount: {text!r}") from exc
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or -exponent != digits:
        raise FormatError(f"{text!r} does not have {digits} decimals for {currency}")
    return value


def plain(value: Decimal) -> str:
    """Exact, no exponent, no trailing zeros, no grouping: 1000, 12.5, 0.0004."""
    value = _require_decimal(value)
    if value == value.to_integral_value():
        return format(value.quantize(Decimal(1)), "f")
    return format(value.normalize(), "f")


def unit_price(value: Decimal) -> str:
    """Unit prices keep their stored precision (never rounded, ADR 0023), at least 2 decimals."""
    value = _require_decimal(value)
    text = plain(value)
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def parse_plain(text: str) -> Decimal:
    try:
        return Decimal(text.strip())
    except InvalidOperation as exc:
        raise FormatError(f"not a number: {text!r}") from exc


def iso_date(value: date | datetime | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    return value.isoformat()


def iso_datetime(value: datetime | None) -> str:
    """UTC, minutes: `2026-12-03 14:00 UTC` (times are rendered in UTC on documents)."""
    if value is None:
        return ""
    return value.strftime("%Y-%m-%d %H:%M UTC")


def country_name(code: str | None) -> str:
    if not code:
        return ""
    found = country(code)
    return found.name if found is not None else code


def address_lines(
    *,
    line1: str,
    line2: str | None,
    city: str,
    region: str | None,
    postal_code: str | None,
    country_code: str,
) -> list[str]:
    city_line = " ".join(p for p in (postal_code, city) if p)
    lines = [line1, line2 or "", city_line, region or "", country_name(country_code).upper()]
    return [line.strip() for line in lines if line and line.strip()]


_ONES = [
    "ZERO",
    "ONE",
    "TWO",
    "THREE",
    "FOUR",
    "FIVE",
    "SIX",
    "SEVEN",
    "EIGHT",
    "NINE",
    "TEN",
    "ELEVEN",
    "TWELVE",
    "THIRTEEN",
    "FOURTEEN",
    "FIFTEEN",
    "SIXTEEN",
    "SEVENTEEN",
    "EIGHTEEN",
    "NINETEEN",
]
_TENS = ["_", "_", "TWENTY", "THIRTY", "FORTY", "FIFTY", "SIXTY", "SEVENTY", "EIGHTY", "NINETY"]
_SCALES = ((10**12, "TRILLION"), (10**9, "BILLION"), (10**6, "MILLION"), (1000, "THOUSAND"))


def _below_thousand(n: int) -> list[str]:
    words: list[str] = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        words += [_ONES[hundreds], "HUNDRED"]
    if rest:
        if rest < 20:
            words.append(_ONES[rest])
        else:
            tens, ones = divmod(rest, 10)
            words.append(_TENS[tens] + (f"-{_ONES[ones]}" if ones else ""))
    return words


def integer_in_words(n: int) -> str:
    """`12345` -> `TWELVE THOUSAND THREE HUNDRED FORTY-FIVE` (international scale)."""
    if n < 0:
        raise ValueError("amounts in words are never negative")
    if n == 0:
        return _ONES[0]
    words: list[str] = []
    for size, name in _SCALES:
        count, n = divmod(n, size)
        if count:
            words += [integer_in_words(count), name]
    words += _below_thousand(n)
    return " ".join(words)


def amount_in_words(amount: Decimal, currency: str) -> str:
    """How banks write an amount on a bill of exchange: `USD TWENTY THOUSAND AND 50/100 ONLY`.
    Rounded like every printed amount (half up, the currency's minor unit); currencies without a
    minor unit print no fraction."""
    rounded = round_money(amount, currency)
    digits = currency_digits(currency)
    whole = int(rounded)
    text = f"{currency} {integer_in_words(whole)}"
    if digits:
        fraction = int((rounded - whole).scaleb(digits))
        text += f" AND {fraction:0{digits}d}/{10**digits}"
    return f"{text} ONLY"
