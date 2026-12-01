"""Ageing buckets for receivables (ADR 0044): current, 1-30, 31-60, 61-90, 90+ days past due.

`today` is the tenant's local date. An invoice due today is current; due yesterday is 1 day late.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.core.payment_constants import BUCKET_ORDER, AgeingBucket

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
