"""ISO 4217 minor units (JPY 0, USD 2, KWD 3), read from the reference CSV the seed loads.

One source of truth: `app/seed/reference/currencies.csv` (ADR 0017/0018). Reading the file instead of
the `currencies` table keeps pricing pure and deterministic, and works before a cell is seeded.
"""

from __future__ import annotations

import csv
from decimal import Decimal
from functools import cache
from pathlib import Path

_CSV = Path(__file__).resolve().parents[1] / "seed" / "reference" / "currencies.csv"


class UnknownCurrencyError(ValueError):
    """Not an ISO 4217 code, or one with no minor unit (gold, SDR, test codes)."""


@cache
def _table() -> dict[str, int | None]:
    with _CSV.open(newline="", encoding="utf-8") as fh:
        return {
            row["code"]: int(row["minor_units"]) if row["minor_units"].strip() else None
            for row in csv.DictReader(fh)
        }


def is_known(code: str) -> bool:
    return code in _table()


def minor_units(code: str) -> int:
    """Digits after the decimal point for `code`. Raises `UnknownCurrencyError`."""
    table = _table()
    if code not in table:
        raise UnknownCurrencyError(f"{code} is not an ISO 4217 currency.")
    digits = table[code]
    if digits is None:
        raise UnknownCurrencyError(f"{code} has no minor unit and can't be used for prices.")
    return digits


def quantum(code: str) -> Decimal:
    """The smallest amount in `code`: 1 for JPY, 0.01 for USD, 0.001 for KWD."""
    return Decimal(1).scaleb(-minor_units(code))


def tradeable_codes() -> frozenset[str]:
    return frozenset(code for code, digits in _table().items() if digits is not None)
