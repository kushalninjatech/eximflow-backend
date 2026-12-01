"""Ageing buckets for receivables (ADR 0044): current, 1-30, 31-60, 61-90, 90+ days past due.

`today` is the tenant's local date. An invoice due today is current; due yesterday is 1 day late.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.core.payment_constants import BUCKET_ORDER, AgeingBucket, FxRateSource
from app.services.payments.money import convert

# Inclusive (low, high) days past due; None = open-ended.
BUCKET_DAYS: dict[AgeingBucket, tuple[int | None, int | None]] = {
    AgeingBucket.CURRENT: (None, 0),
    AgeingBucket.D1_30: (1, 30),
    AgeingBucket.D31_60: (31, 60),
    AgeingBucket.D61_90: (61, 90),
    AgeingBucket.D90_PLUS: (91, None),
}


def days_overdue(due: date, today: date) -> int:
    """Positive when late, 0 on the due date, negative before it."""
    return (today - due).days


def bucket_for(due: date, today: date) -> AgeingBucket:
    late = days_overdue(due, today)
    for bucket in BUCKET_ORDER:
        low, high = BUCKET_DAYS[bucket]
        if (low is None or late >= low) and (high is None or late <= high):
            return bucket
    raise AssertionError("buckets cover every integer")  # pragma: no cover


def due_date_range(bucket: AgeingBucket, today: date) -> tuple[date | None, date | None]:
    """Inclusive due-date bounds (earliest, latest) of a bucket, for filtering in SQL."""
    low, high = BUCKET_DAYS[bucket]
    earliest = today - timedelta(days=high) if high is not None else None
    latest = today - timedelta(days=low) if low is not None else None
    return earliest, latest


@dataclass(frozen=True)
class BucketTotal:
    bucket: AgeingBucket
    currency: str
    amount: Decimal
    count: int


def ageing(items: Iterable[tuple[date, str, Decimal]], today: date) -> list[BucketTotal]:
    """(due date, currency, outstanding) → totals per bucket and currency, never summed across
    currencies. Ordered by bucket, then currency."""
    sums: dict[tuple[AgeingBucket, str], tuple[Decimal, int]] = {}
    for due, currency, amount in items:
        key = (bucket_for(due, today), currency)
        total, count = sums.get(key, (Decimal(0), 0))
        sums[key] = (total + amount, count + 1)
    order = {b: n for n, b in enumerate(BUCKET_ORDER)}
    return [
        BucketTotal(bucket, currency, amount, count)
        for (bucket, currency), (amount, count) in sorted(
            sums.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])
        )
    ]


# ---------------------------------------------------------------- base currency (ADR 0103)

# Report rates: the most recent within this many days; a tie on the date prefers these sources.
REPORT_RATE_MAX_AGE_DAYS = 31
SOURCE_PREFERENCE: tuple[FxRateSource, ...] = (
    FxRateSource.REFERENCE,
    FxRateSource.BANK,
    FxRateSource.MANUAL,
)
_RATE_SCALE = Decimal("0.00000001")


@dataclass(frozen=True)
class RateRow:
    """A recorded rate: 1 `base` = `rate` `quote` on `rate_date`."""

    id: uuid.UUID
    base: str
    quote: str
    rate_date: date
    rate: Decimal
    source: FxRateSource


@dataclass(frozen=True)
class ReportRate:
    """1 `currency` = `rate` units of the base currency."""

    currency: str
    rate: Decimal
    rate_date: date
    source: FxRateSource
    fx_rate_id: uuid.UUID
    inverse: bool


def report_rate(
    rows: Iterable[RateRow],
    currency: str,
    base: str,
    on: date,
    *,
    max_age_days: int = REPORT_RATE_MAX_AGE_DAYS,
    source: FxRateSource | None = None,
) -> ReportRate | None:
    """The rate the ageing report converts `currency` to `base` with: the most recent one dated
    on or before `on` and at most `max_age_days` old, direct or the inverse of the opposite pair;
    on the same date the preferred source wins, then a direct rate, then the newest record."""
    oldest = on - timedelta(days=max_age_days)
    candidates: list[tuple[RateRow, bool]] = []
    for r in rows:
        if source is not None and r.source is not source:
            continue
        if not oldest <= r.rate_date <= on or r.rate <= 0:
            continue
        if (r.base, r.quote) == (currency, base):
            candidates.append((r, False))
        elif (r.base, r.quote) == (base, currency):
            candidates.append((r, True))
    if not candidates:
        return None

    def rank(item: tuple[RateRow, bool]) -> tuple[date, int, int, uuid.UUID]:
        row, inverse = item
        return (row.rate_date, -SOURCE_PREFERENCE.index(row.source), 0 if inverse else 1, row.id)

    row, inverse = max(candidates, key=rank)
    rate = (Decimal(1) / row.rate).quantize(_RATE_SCALE) if inverse else row.rate
    return ReportRate(currency, rate, row.rate_date, row.source, row.id, inverse)


def to_base(amount: Decimal, currency: str, base: str, rate: ReportRate | None) -> Decimal | None:
    """`amount` in the base currency, rounded once; None without a rate."""
    if currency == base:
        return amount
    if rate is None:
        return None
    return convert(amount, rate.rate, base)


def exact_base(
    amount: Decimal, currency: str, base: str, rate: ReportRate | None
) -> Decimal | None:
    """`amount` in the base currency, not rounded (a part of a figure that is rounded once, as a
    whole, with `round_money`); None without a rate."""
    if currency == base:
        return amount
    if rate is None:
        return None
    return amount * rate.rate
