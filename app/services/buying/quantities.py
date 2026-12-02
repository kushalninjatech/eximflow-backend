"""Exact quantities across units (ADR 0139 §2, ADR 0140), pure.

A quantity entered in one unit is stored in another (a receipt counted in bags, the PO line in
kilograms, the lot in the product's own unit). Conversions use the product's typed factors and the
reference SI factors (`UnitConverter`, ADR 0082). The stored value is NUMERIC(18,4): a conversion
whose exact result needs more than four decimals is refused, never rounded, so on-hand, received
and billed quantities always add up.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.core.buying_constants import ExpiryState
from app.services.product_units import UnitConverter

QTY_PLACES = Decimal("0.0001")
# NUMERIC(18,4): 14 digits before the point.
MAX_QUANTITY = Decimal("99999999999999.9999")


class QuantityError(ValueError):
    """A quantity that can't be expressed exactly in the unit it must be stored in."""

    def __init__(self, code: str, **details: Any) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


def exact4(value: Decimal) -> Decimal | None:
    """`value` at four decimals when that is exact, else None."""
    if not value.is_finite():
        return None
    quantized = value.quantize(QTY_PLACES)
    return quantized if quantized == value else None


def convert_exact(
    quantity: Decimal, from_unit: str, to_unit: str, converter: UnitConverter
) -> Decimal:
    """`quantity` of `from_unit` in `to_unit`, exact at four decimals.

    Raises `QuantityError("unit_not_convertible")` when the units don't convert for this product
    and `QuantityError("quantity_not_exact")` when the result would need rounding.
    """
    if from_unit == to_unit:
        exact = exact4(quantity)
        if exact is None:
            raise QuantityError("quantity_not_exact", quantity=format(quantity, "f"), unit=to_unit)
        return exact
    converted = converter.convert(quantity, from_unit, to_unit)
    if converted is None:
        raise QuantityError("unit_not_convertible", from_unit=from_unit, to_unit=to_unit)
    exact = exact4(converted)
    if exact is None or abs(exact) > MAX_QUANTITY:
        raise QuantityError(
            "quantity_not_exact",
            quantity=format(quantity, "f"),
            from_unit=from_unit,
            to_unit=to_unit,
        )
    return exact


def with_tolerance(base: Decimal, pct: Decimal) -> Decimal:
    """`base` plus `pct` percent of it (exact; no rounding)."""
    return base + base * pct / Decimal(100)


def expiry_state(expires_on: date | None, today: date, alert_days: int) -> ExpiryState:
    """A lot is usable through its expiry date; it is expiring from `alert_days` before it."""
    if expires_on is None:
        return ExpiryState.NO_EXPIRY
    if today > expires_on:
        return ExpiryState.EXPIRED
    if (expires_on - today).days <= alert_days:
        return ExpiryState.EXPIRING
    return ExpiryState.OK
