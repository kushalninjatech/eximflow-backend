"""Deterministic normalisers named by the canonical field registry (BUILD_PROMPT §8.2 step 4).

`normalize(normalizer, data_type, value)` turns a value as printed (or as typed by a reviewer) into
the form cross-document checks compare. It is pure and never guesses:

- a value that can't be what the field holds (a date that isn't a date) raises
  `NormalizationError` with a message safe to show the person who typed it;
- a value that needs master data to resolve (a country or port written as a name) returns `None`,
  and the lookup happens later, outside this module.

Quantities carry a UN/ECE Rec 20 unit (hard rule 8): KGM kilogram, MTQ cubic metre.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import JsonValue

from app.core.document_constants import FieldDataType, FieldNormalizer

_FOUR_DP = Decimal("0.0001")


class NormalizationError(ValueError):
    """The value can't be what this field holds. `str(exc)` is safe to show the user."""


# ---------------------------------------------------------------- text


def _clean(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def _upper(value: str) -> str:
    return _clean(value).upper()


def _strip_punct(value: str) -> str:
    kept = "".join(c if c.isalnum() else " " for c in _upper(value))
    return " ".join(kept.split())


# ---------------------------------------------------------------- numbers

_NUMBER = re.compile(r"[-+]?\d(?:[\d.,'\u00a0\u202f ]*\d)?")
_GROUPED_COMMA = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_GROUPED_DOT = re.compile(r"^\d{1,3}(?:\.\d{3})+$")


def parse_decimal(value: str) -> Decimal:
    """The first number in `value`. Handles 12,450.00 / 12.450,00 / 12 450,5 / 1'234.5.

    A lone comma followed by exactly three digits ("1,234") is read as a thousands separator.
    """
    match = _NUMBER.search(unicodedata.normalize("NFKC", value))
    if match is None:
        raise NormalizationError("Enter a number.")
    raw = re.sub(r"['\u00a0\u202f ]", "", match.group())
    sign = ""
    if raw[0] in "+-":
        sign, raw = ("-" if raw[0] == "-" else ""), raw[1:]
    if "," in raw and "." in raw:
        decimal_sep = "," if raw.rfind(",") > raw.rfind(".") else "."
        thousands = "." if decimal_sep == "," else ","
        raw = raw.replace(thousands, "").replace(decimal_sep, ".")
    elif "," in raw:
        if _GROUPED_COMMA.match(raw):
            raw = raw.replace(",", "")
        elif raw.count(",") == 1:
            raw = raw.replace(",", ".")
        else:
            raise NormalizationError("Enter a number like 12450.50.")
    elif raw.count(".") > 1:
        if not _GROUPED_DOT.match(raw):
            raise NormalizationError("Enter a number like 12450.50.")
        raw = raw.replace(".", "")
    try:
        return Decimal(sign + raw)
    except InvalidOperation:  # pragma: no cover - the regex only lets digits and separators in
        raise NormalizationError("Enter a number.") from None


def _plain(number: Decimal) -> str:
    """Up to 4 decimal places, no exponent, no trailing zeros."""
    q = number.quantize(_FOUR_DP)
    text = format(q, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _after_number(value: str) -> str:
    match = _NUMBER.search(unicodedata.normalize("NFKC", value))
    rest = value[match.end() :] if match else value
    return " ".join(rest.split()).casefold().strip(" .")


_KG_UNITS: dict[str, Decimal] = {
    **dict.fromkeys(("", "kg", "kgs", "kgm", "kilo", "kilos", "kilogram", "kilograms"), Decimal(1)),
    **dict.fromkeys(("g", "gr", "grs", "gram", "grams", "grm"), Decimal("0.001")),
    **dict.fromkeys(
        ("t", "mt", "tne", "tonne", "tonnes", "metric ton", "metric tons"), Decimal(1000)
    ),
    **dict.fromkeys(("lb", "lbs", "lbr", "pound", "pounds"), Decimal("0.45359237")),
}
_CBM_UNITS: dict[str, Decimal] = {
    **dict.fromkeys(
        (
            "",
            "cbm",
            "m3",
            "m\u00b3",
            "mtq",
            "cu m",
            "cu.m",
            "cu. m",
            "cubic meter",
            "cubic meters",
            "cubic metre",
            "cubic metres",
        ),
        Decimal(1),
    ),
    **dict.fromkeys(
        ("cft", "ft3", "ft\u00b3", "cu ft", "cu.ft", "cu. ft", "cubic feet", "cubic foot"),
        Decimal("0.028316846592"),
    ),
    **dict.fromkeys(("l", "ltr", "ltrs", "litre", "litres", "liter", "liters"), Decimal("0.001")),
}


def _quantity(value: str, units: dict[str, Decimal], rec20: str, hint: str) -> dict[str, JsonValue]:
    number = parse_decimal(value)
    unit = _after_number(value)
    factor = units.get(unit)
    if factor is None:
        raise NormalizationError(f"Write the unit as {hint}.")
    return {"value": _plain(number * factor), "unit": rec20}


# ---------------------------------------------------------------- dates

_MONTHS = {
    name: n
    for n, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}
_ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_NUMERIC = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
_DAY_MONTH_NAME = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?[-/. ]+([a-z]+)\.?[-/., ]+(\d{4})$")
_MONTH_NAME_DAY = re.compile(r"^([a-z]+)\.?[ ]+(\d{1,2})(?:st|nd|rd|th)?,?[ ]+(\d{4})$")
_DATE_HINT = "Enter a date like 2026-12-01."


def _make_date(year: int, month: int, day: int) -> str:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        raise NormalizationError(_DATE_HINT) from None


def parse_date(value: str) -> str:
    """ISO 8601 date. Numeric day/month orders are accepted only when unambiguous."""
    text = " ".join(unicodedata.normalize("NFKC", value).split()).casefold()
    if m := _ISO.match(text):
        return _make_date(int(m[1]), int(m[2]), int(m[3]))
    if m := _NUMERIC.match(text):
        first, second, year = int(m[1]), int(m[2]), int(m[3])
        if first > 12 >= second:
            return _make_date(year, second, first)
        if second > 12 >= first:
            return _make_date(year, first, second)
        if first == second:
            return _make_date(year, first, second)
        raise NormalizationError("Write the date as 2026-12-01 so day and month can't be mixed up.")
    if (m := _DAY_MONTH_NAME.match(text)) and m[2] in _MONTHS:
        return _make_date(int(m[3]), _MONTHS[m[2]], int(m[1]))
    if (m := _MONTH_NAME_DAY.match(text)) and m[1] in _MONTHS:
        return _make_date(int(m[3]), _MONTHS[m[1]], int(m[2]))
    raise NormalizationError(_DATE_HINT)


# ---------------------------------------------------------------- codes

_CURRENCY_SYMBOLS = {
    "\u20ac": "EUR",
    "\u00a3": "GBP",
    "\u20b9": "INR",
    "\u20a9": "KRW",
    "\u20ba": "TRY",
    "\u20ab": "VND",
}
_CURRENCY = re.compile(r"\b([A-Z]{3})\b")
_CONTAINER = re.compile(r"([A-Z]{4})\s?(\d{6})\s?-?\s?(\d)")
_UNLOCODE = re.compile(r"^[A-Z]{2}[A-Z2-9]{3}$")


def _currency(value: str) -> str | None:
    text = _upper(value)
    for symbol, code in _CURRENCY_SYMBOLS.items():
        if symbol in text:
            return code
    match = _CURRENCY.search(text)
    if match:
        return match.group(1)
    if any(s in text for s in "$\u00a5"):
        return None  # shared by several currencies: resolve from context, not here
    raise NormalizationError("Enter a 3-letter currency code like USD.")


def _money(value: str) -> dict[str, JsonValue]:
    amount = parse_decimal(value)
    try:
        currency = _currency(value)
    except NormalizationError:
        currency = None
    return {"amount": format(amount.quantize(_FOUR_DP), "f"), "currency": currency}


def _containers(value: str) -> list[JsonValue]:
    found = ["".join(m.groups()) for m in _CONTAINER.finditer(_upper(value))]
    if not found:
        raise NormalizationError("Enter container numbers like MSCU1234567.")
    return list(dict.fromkeys(found))


def _upper_list(value: str) -> list[JsonValue]:
    items = [_upper(part) for part in re.split(r"[,;\n]+", value)]
    return [i for i in dict.fromkeys(items) if i]


_TRUE = {"yes", "y", "true", "1", "clean", "on board", "shipped on board"}
_FALSE = {"no", "n", "false", "0", "not clean", "claused"}


def _boolean(value: str) -> bool:
    text = _clean(value).casefold()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise NormalizationError("Enter yes or no.")


def _percent(value: str) -> str:
    return _plain(parse_decimal(value.replace("%", " ")))


def _int(value: str) -> int:
    number = parse_decimal(value)
    if number != number.to_integral_value():
        raise NormalizationError("Enter a whole number.")
    return int(number)


def _digits(value: str) -> str:
    digits = "".join(c for c in unicodedata.normalize("NFKC", value) if c.isdigit())
    if not digits:
        raise NormalizationError("Enter at least one digit.")
    return digits


def _country(value: str) -> str | None:
    text = _upper(value)
    return text if re.fullmatch(r"[A-Z]{2}", text) else None


def _port(value: str) -> str | None:
    text = "".join(_upper(value).split())
    return text if _UNLOCODE.match(text) else None


# ---------------------------------------------------------------- dispatch

_DEFAULT_FOR_TYPE: dict[FieldDataType, FieldNormalizer | None] = {
    FieldDataType.TEXT: None,
    FieldDataType.NUMBER: FieldNormalizer.DECIMAL,
    FieldDataType.DATE: FieldNormalizer.ISO_DATE,
    FieldDataType.MONEY: FieldNormalizer.MONEY,
    FieldDataType.LIST: FieldNormalizer.UPPER_LIST,
    FieldDataType.ADDRESS: FieldNormalizer.ADDRESS_NORM,
    FieldDataType.CODE: FieldNormalizer.UPPER_STRIP_SPACE,
    FieldDataType.BOOLEAN: FieldNormalizer.BOOLEAN,
}


def normalize(
    normalizer: FieldNormalizer | None, data_type: FieldDataType, value: str | None
) -> JsonValue:
    """The comparable form of `value`, `None` when it needs a lookup, or `NormalizationError`."""
    if value is None or not value.strip():
        return None
    kind = normalizer or _DEFAULT_FOR_TYPE[data_type]
    match kind:
        case None:
            return _clean(value)
        case FieldNormalizer.UPPER:
            return _upper(value)
        case FieldNormalizer.UPPER_STRIP_PUNCT:
            return _strip_punct(value)
        case FieldNormalizer.UPPER_STRIP_SPACE:
            return "".join(_upper(value).split())
        case FieldNormalizer.UPPER_COLLAPSE_WS | FieldNormalizer.ADDRESS_NORM:
            return _upper(value)
        case FieldNormalizer.DIGITS_ONLY:
            return _digits(value)
        case FieldNormalizer.ISO_DATE:
            return parse_date(value)
        case FieldNormalizer.MONEY:
            return _money(value)
        case FieldNormalizer.DECIMAL:
            return _plain(parse_decimal(value))
        case FieldNormalizer.PERCENT:
            return _percent(value)
        case FieldNormalizer.INT:
            return _int(value)
        case FieldNormalizer.UNIT_AWARE:
            unit = _after_number(value).upper()
            return {"value": _plain(parse_decimal(value)), "unit_text": unit or None}
        case FieldNormalizer.UNIT_TO_KG:
            return _quantity(value, _KG_UNITS, "KGM", "kg, t or lb")
        case FieldNormalizer.UNIT_TO_CBM:
            return _quantity(value, _CBM_UNITS, "MTQ", "cbm or cft")
        case FieldNormalizer.COUNTRY_TO_ISO2:
            return _country(value)
        case FieldNormalizer.PORT_TO_UNLOCODE:
            return _port(value)
        case FieldNormalizer.CURRENCY:
            return _currency(value)
        case FieldNormalizer.ISO6346_LIST:
            return _containers(value)
        case FieldNormalizer.UPPER_LIST:
            return _upper_list(value)
        case FieldNormalizer.BOOLEAN:
            return _boolean(value)
