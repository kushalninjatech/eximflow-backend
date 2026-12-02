"""Converting amounts to a base currency with the newest recorded rate within 30 days (ADR 0089
§1, 0130 §5, 0132 §2): each amount converted once, rounded once to the base currency's minor
unit; an amount without a rate is reported, never guessed. Pure: no I/O."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.core.sales_constants import FX_MAX_AGE_DAYS
from app.services.payments.matching import FxRate, find_rate
from app.services.pricing import round_money


@dataclass(frozen=True)
class Converted:
    amount: Decimal
    rate: Decimal
    rate_date: date | None


class Converter:
    def __init__(self, rates: Iterable[FxRate], base: str, on: date) -> None:
        self._rates = list(rates)
        self.base = base
        self.on = on

    def convert(self, amount: Decimal, currency: str) -> Converted | None:
        """`amount` in `currency` as base currency, or None when no rate is recorded."""
        if currency == self.base:
            return Converted(round_money(amount, self.base), Decimal(1), None)
        rate = find_rate(self._rates, currency, self.base, self.on, max_age_days=FX_MAX_AGE_DAYS)
        if rate is None:
            return None
        return Converted(round_money(amount * rate.rate, self.base), rate.rate, rate.rate_date)
