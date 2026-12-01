"""Ageing buckets at their boundaries (frozen dates)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.core.payment_constants import AgeingBucket
from app.services.payments.ageing import (
    BucketTotal,
    ageing,
    bucket_for,
    days_overdue,
    due_date_range,
)

TODAY = date(2026, 12, 1)


@pytest.mark.parametrize(
    ("late", "bucket"),
    [
        (-30, AgeingBucket.CURRENT),
        (-1, AgeingBucket.CURRENT),
        (0, AgeingBucket.CURRENT),
        (1, AgeingBucket.D1_30),
        (30, AgeingBucket.D1_30),
        (31, AgeingBucket.D31_60),
        (60, AgeingBucket.D31_60),
        (61, AgeingBucket.D61_90),
        (90, AgeingBucket.D61_90),
        (91, AgeingBucket.D90_PLUS),
        (400, AgeingBucket.D90_PLUS),
    ],
)
def test_bucket_boundaries(late: int, bucket: AgeingBucket) -> None:
    due = TODAY - timedelta(days=late)
    assert days_overdue(due, TODAY) == late
    assert bucket_for(due, TODAY) is bucket


@pytest.mark.parametrize("bucket", list(AgeingBucket))
def test_due_date_range_agrees_with_bucket_for(bucket: AgeingBucket) -> None:
    earliest, latest = due_date_range(bucket, TODAY)
    for late in range(-5, 120):
        due = TODAY - timedelta(days=late)
        inside = (earliest is None or due >= earliest) and (latest is None or due <= latest)
        assert inside == (bucket_for(due, TODAY) is bucket), (bucket, late)


def test_ageing_totals_per_bucket_and_currency_never_mixed() -> None:
    items = [
        (TODAY, "USD", Decimal("100.00")),
        (TODAY - timedelta(days=1), "USD", Decimal("50.00")),
        (TODAY - timedelta(days=2), "USD", Decimal("25.00")),
        (TODAY - timedelta(days=2), "EUR", Decimal("10.00")),
        (TODAY - timedelta(days=95), "USD", Decimal("1.00")),
    ]
    assert ageing(items, TODAY) == [
        BucketTotal(AgeingBucket.CURRENT, "USD", Decimal("100.00"), 1),
        BucketTotal(AgeingBucket.D1_30, "EUR", Decimal("10.00"), 1),
        BucketTotal(AgeingBucket.D1_30, "USD", Decimal("75.00"), 2),
        BucketTotal(AgeingBucket.D90_PLUS, "USD", Decimal("1.00"), 1),
    ]
