"""Cell parsers of the open-balance import kinds (ADR 0112 §5). Pure; each raises `ParseError`
with a stable code of `copy.IMPORT_ROW_ERRORS` and its parameters.

- **Dates are read day first** (30/11/2026, 30.11.2026, 30-Nov-2026, 2026-11-30; Excel date cells
  arrive as ISO). A numeric date whose second number can't be a month (11/30/2026) is refused as
  month-first rather than swapped, so a US-style sheet never shifts dates silently.
- **A decimal mark is never guessed.** A point is the decimal mark; commas, spaces and apostrophes
  group thousands (1,25,000.00 = 125000). With both marks the last one is the decimal mark
  (1.250,50 = 1250.50). A comma is a decimal mark only without a point and when it isn't followed
  by exactly three digits: "12,5" is 12.5, but "12,500" is refused as ambiguous (12.5 or 12500).
- **Money fits its currency** (no more decimals than ISO 4217 allows) and is positive unless zero
  is allowed (an outstanding amount).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation

from app.services.payments.money import fits_minor_unit
from app.validators.container import validate_container_number

MAX_BREAKS = 20
# NUMERIC(18,4): 14 digits before the point.
MAX_AMOUNT = Decimal("99999999999999.9999")

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
    "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip


class ParseError(ValueError):
    """`code` is a key of `copy.IMPORT_ROW_ERRORS`; `params` fill its message."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


# ---------------------------------------------------------------- dates


def _year(text: str) -> int:
    year = int(text)
    return 2000 + year if len(text) == 2 else year


def _make(year: int, month: int, day: int, raw: str) -> date:
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise ParseError("date_invalid", value=raw) from exc


def _month(word: str) -> int | None:
    word = word.casefold().rstrip(".")
    return _MONTHS.get(word[:4] if word.startswith("sept") else word[:3])


def parse_date(value: str) -> date:
    raw = value.strip()
    text = raw.split("T", 1)[0].split(" ", 1)[0] if re.match(r"^\d{4}-\d", raw) else raw
    if m := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text):
        return _make(int(m[1]), int(m[2]), int(m[3]), raw)
    if m := re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})", text):
        first, second = int(m[1]), int(m[2])
        if second > 12 and first <= 12:
            raise ParseError("date_month_first", value=raw)
        return _make(_year(m[3]), second, first, raw)
    if m := re.fullmatch(r"(\d{1,2})[-\s/.]+([A-Za-z]{3,9})\.?[-\s/.,]+(\d{4}|\d{2})", text):
        month = _month(m[2])
        if month is not None:
            return _make(_year(m[3]), month, int(m[1]), raw)
    if m := re.fullmatch(r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})", text):
        month = _month(m[1])
        if month is not None:
            return _make(int(m[3]), month, int(m[2]), raw)
    raise ParseError("date_invalid", value=raw)


# ---------------------------------------------------------------- numbers


def parse_decimal(value: str) -> Decimal:
    raw = value.strip()
    # A currency code or symbol around the number ("USD 1,250.00", "1250 EUR", "$1,250.00").
    text = re.sub(r"^[A-Za-z]{3}\s*|\s*[A-Za-z]{3}$", "", raw)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Sc")
    text = re.sub(r"[\s']", "", text)
    negative = text.startswith("-")
    body = text[1:] if negative else text
    if not body or not re.fullmatch(r"[\d.,]+", body) or not re.search(r"\d", body):
        raise ParseError("not_a_number", value=raw)
    if "." in body and "," in body:
        decimal_mark = "." if body.rfind(".") > body.rfind(",") else ","
        group = "," if decimal_mark == "." else "."
        integer, _, fraction = body.rpartition(decimal_mark)
        if decimal_mark in integer:
            raise ParseError("not_a_number", value=raw)
        digits = integer.replace(group, "") + "." + fraction
    elif "," in body:
        parts = body.split(",")
        if len(parts) > 2:
            digits = body.replace(",", "")
        else:
            integer, fraction = parts
            if len(fraction) == 3 and integer not in ("", "0") and len(integer) <= 3:
                raise ParseError("number_ambiguous", value=raw)
            digits = f"{integer}.{fraction}"
    elif body.count(".") > 1:
        digits = body.replace(".", "")
    else:
        digits = body
    if not re.fullmatch(r"\d+(?:\.\d+)?", digits):
        raise ParseError("not_a_number", value=raw)
    try:
        number = Decimal(digits)
    except InvalidOperation as exc:  # pragma: no cover - the pattern above admits only digits
        raise ParseError("not_a_number", value=raw) from exc
    return -number if negative else number


def parse_amount(value: str, currency: str, allow_zero: bool = False) -> Decimal:
    """Money in `currency`: positive (or zero when allowed), within NUMERIC(18,4), and with no
    more decimals than the currency has."""
    amount = parse_decimal(value)
    if amount < 0 or (amount == 0 and not allow_zero):
        raise ParseError("not_positive", value=value.strip())
    if amount > MAX_AMOUNT:
        raise ParseError("out_of_range", low=0, high=MAX_AMOUNT)
    if not fits_minor_unit(amount, currency):
        raise ParseError("amount_precision", value=value.strip(), currency=currency)
    return amount


def parse_quantity(value: str) -> Decimal:
    """A positive quantity with at most 4 decimals (NUMERIC(18,4))."""
    qty = parse_decimal(value)
    if qty <= 0:
        raise ParseError("not_positive", value=value.strip())
    if qty > MAX_AMOUNT or qty.as_tuple().exponent < -4:  # type: ignore[operator]
        raise ParseError("out_of_range", low=0, high=MAX_AMOUNT)
    return qty


def parse_percent(value: str) -> Decimal:
    pct = parse_decimal(value.replace("%", ""))
    if not Decimal(0) <= pct <= Decimal(100):
        raise ParseError("out_of_range", low=0, high=100)
    return pct


def parse_breaks(value: str) -> list[tuple[Decimal, Decimal]]:
    """Quantity breaks "100=9.50; 500=9.00" (also `:` or `@`): from this quantity up, this unit
    price. Sorted by quantity; quantities unique and positive, prices not negative."""
    out: dict[Decimal, Decimal] = {}
    parts = [p for p in re.split(r"[;\n|]", value) if p.strip()]
    if not parts or len(parts) > MAX_BREAKS:
        raise ParseError("breaks_invalid", value=value.strip(), limit=MAX_BREAKS)
    for part in parts:
        m = re.fullmatch(r"\s*([^=:@]+?)\s*[=:@]\s*(.+?)\s*", part)
        if m is None:
            raise ParseError("breaks_invalid", value=value.strip(), limit=MAX_BREAKS)
        try:
            qty, price = parse_decimal(m[1]), parse_decimal(m[2])
        except ParseError as exc:
            raise ParseError("breaks_invalid", value=value.strip(), limit=MAX_BREAKS) from exc
        if qty <= 0 or price < 0 or qty in out:
            raise ParseError("breaks_invalid", value=value.strip(), limit=MAX_BREAKS)
        out[qty] = price
    return sorted(out.items())


def parse_containers(value: str) -> list[str]:
    """ISO 6346 container numbers separated by commas, semicolons, slashes or new lines."""
    out: list[str] = []
    for part in re.split(r"[,;/\n]", value):
        if not part.strip():
            continue
        result = validate_container_number(part)
        if not result.ok or result.value is None:
            raise ParseError("container_invalid", value=part.strip())
        if result.value not in out:
            out.append(result.value)
    return out


# ---------------------------------------------------------------- words


def parse_words(value: str) -> str:
    """Lower case, accents and punctuation removed, spaces collapsed ("Cargo-Ready" ->
    "cargo ready")."""
    text = unicodedata.normalize("NFKD", value)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text).replace("_", " ").split())


def parse_choice[T](value: str, words: Mapping[str, T]) -> T:
    """One of `words` (keys already in `parse_words` form)."""
    found = words.get(parse_words(value))
    if found is None:
        raise ParseError("choice_unknown", value=value.strip())
    return found
