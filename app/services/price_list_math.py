"""Price-list arithmetic (ADR 0083), pure: bulk changes, rounding and currency conversion.

Unit prices keep 4 decimals and are not rounded to the currency's minor unit (ADR 0023 §1): a
person may round them to a step (0.05, 1, 10...) on purpose, half up, up or down. Every result is
exactly representable in NUMERIC(18,4).
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from app.core.pricing_constants import BulkUpdateMethod, RoundingMode

PRICE_PLACES = Decimal("0.0001")
MAX_PRICE = Decimal("99999999999999.9999")  # NUMERIC(18, 4)
_ROUNDING = {
    RoundingMode.HALF_UP: ROUND_HALF_UP,
    RoundingMode.UP: ROUND_CEILING,
    RoundingMode.DOWN: ROUND_FLOOR,
}


def round_price(
    price: Decimal, *, step: Decimal | None = None, mode: RoundingMode = RoundingMode.HALF_UP
) -> Decimal:
    """`price` on a multiple of `step` (or to 4 decimals without one), rounded by `mode`."""
    rounding = _ROUNDING[mode]
    if step is None:
        return price.quantize(PRICE_PLACES, rounding=rounding)
    if step <= 0:
        raise ValueError("step must be positive")
    steps = (price / step).to_integral_value(rounding=rounding)
    return (steps * step).quantize(PRICE_PLACES, rounding=ROUND_HALF_UP)


def adjust_price(
    price: Decimal,
    method: BulkUpdateMethod,
    value: Decimal,
    *,
    step: Decimal | None = None,
    mode: RoundingMode = RoundingMode.HALF_UP,
) -> Decimal:
    """A bulk change: `value` percent (+5 raises by 5%) or `value` currency units (-0.25)."""
    if method is BulkUpdateMethod.PERCENT:
        changed = price * (Decimal(100) + value) / Decimal(100)
    else:
        changed = price + value
    return round_price(changed, step=step, mode=mode)


def convert_price(
    price: Decimal,
    rate: Decimal,
    *,
    step: Decimal | None = None,
    mode: RoundingMode = RoundingMode.HALF_UP,
) -> Decimal:
    """A price in another currency: 1 unit of the old currency = `rate` units of the new one."""
    if rate <= 0:
        raise ValueError("rate must be positive")
    return round_price(price * rate, step=step, mode=mode)
