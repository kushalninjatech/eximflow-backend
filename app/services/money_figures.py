"""Money figures per currency and in the base currency at one listed rate per currency (ADR 0103
rule): moved unchanged out of the owner dashboard (#661) so money at risk follows the same rule.

A figure is per currency first (never summed across currencies), then in the base currency at the
listed rates; a figure whose currencies lack a rate has no base value."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.core.payment_constants import FxRateSource
from app.repositories.payments import PaymentRepositories
from app.schemas.money import CurrencyFigure, MoneyFigure
from app.services.payments.ageing import REPORT_RATE_MAX_AGE_DAYS, RateRow
from app.services.payments.realised_fx import BaseRate, table_rate, to_base


@dataclass(frozen=True)
class Amount:
    currency: str
    amount: Decimal
    count: int


async def listed_rates(
    repos: PaymentRepositories, currencies: set[str], base: str, today: date
) -> dict[str, BaseRate]:
    """One listed rate per currency to `base` as of `today` (currencies without one are absent)."""
    if not currencies:
        return {}
    rows = [
        RateRow(r.id, r.base, r.quote, r.rate_date, r.rate, FxRateSource(r.source))
        for r in await repos.fx_rates.around(
            [*sorted(currencies), base], on=today, max_age_days=REPORT_RATE_MAX_AGE_DAYS
        )
    ]
    out: dict[str, BaseRate] = {}
    for code in currencies:
        found = table_rate(rows, code, base, today)
        if found is not None:
            out[code] = found
    return out


class Figures:
    """Builds money figures per currency and in the base currency at the listed rates."""

    def __init__(self, base: str, rates: dict[str, BaseRate]) -> None:
        self._base = base
        self._rates = rates

    def make(self, amounts: Iterable[Amount]) -> MoneyFigure:
        rows = merge(amounts)
        total = Decimal(0)
        missing: list[str] = []
        for row in rows:
            if row.currency == self._base:
                total += row.amount
                continue
            rate = self._rates.get(row.currency)
            if rate is None:
                missing.append(row.currency)
                continue
            total += to_base(row.amount, row.currency, self._base, rate)
        return MoneyFigure(
            amounts=[
                CurrencyFigure(currency=r.currency, amount=r.amount, count=r.count) for r in rows
            ],
            base=None if missing else total,
            missing_rates=missing,
        )

    def hidden(self, amounts: Iterable[Amount]) -> MoneyFigure:
        rows = merge(amounts)
        return MoneyFigure(
            amounts=[CurrencyFigure(currency=r.currency, amount=None, count=r.count) for r in rows],
            base=None,
        )


def merge(amounts: Iterable[Amount]) -> list[Amount]:
    sums: dict[str, tuple[Decimal, int]] = {}
    for a in amounts:
        total, count = sums.get(a.currency, (Decimal(0), 0))
        sums[a.currency] = (total + a.amount, count + a.count)
    return [Amount(c, v, n) for c, (v, n) in sorted(sums.items())]
