"""Decimal helpers for receivables: minor units, rounding once, FX conversion (ADR 0043).

Floats are refused everywhere (`TypeError`), like `app/services/pricing.py`.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from app.validators.iso import minor_units

ZERO = Decimal(0)


def digits(currency: str) -> int:
    """ISO 4217 minor units; 2 for codes without one (they are refused on input anyway)."""
    found = minor_units(currency)
    return 2 if found is None else found


def quantum(currency: str) -> Decimal:
    return Decimal(1).scaleb(-digits(currency))


def ensure_decimal(value: object) -> Decimal:
    if isinstance(value, float) or not isinstance(value, Decimal | int):
        raise TypeError("money must be Decimal (or int), never float")
    return Decimal(value)


def round_money(amount: Decimal, currency: str) -> Decimal:
    """Round once, half up (commercial rounding), to the currency's minor unit."""
    return ensure_decimal(amount).quantize(quantum(currency), rounding=ROUND_HALF_UP)


def convert(amount: Decimal, rate: Decimal, to_currency: str) -> Decimal:
    """`amount` in the base currency x `rate` (quote per 1 base), rounded once in the quote."""
    return round_money(ensure_decimal(amount) * ensure_decimal(rate), to_currency)


def convert_back(amount: Decimal, rate: Decimal, to_currency: str) -> Decimal:
    """Quote-currency `amount` ÷ `rate`, rounded once in the base currency."""
    r = ensure_decimal(rate)
    if r <= 0:
        raise ValueError("an FX rate must be positive")
    return round_money(ensure_decimal(amount) / r, to_currency)


def fits_minor_unit(amount: Decimal, currency: str) -> bool:
    return ensure_decimal(amount) == round_money(amount, currency)


def fmt(amount: Decimal, currency: str) -> str:
    """`USD 1,250.00` for display strings (reasons, reminder text)."""
    return f"{currency} {round_money(amount, currency):,.{digits(currency)}f}"
