"""Buyer payment patterns learned from settled invoices."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.services.payments.patterns import (
    PatternKind,
    Settled,
    expected_payment_date,
    payment_pattern,
)

DUE = date(2026, 6, 1)


def history(*days_late: int) -> list[Settled]:
    return [
        Settled(DUE + timedelta(days=30 * n), DUE + timedelta(days=30 * n + late))
        for n, late in enumerate(days_late)
    ]


def test_not_enough_history() -> None:
    p = payment_pattern(history(4, 5))
    assert p.kind is PatternKind.NOT_ENOUGH_HISTORY
    assert p.sample_size == 2
    assert p.average_days_late is None
    assert expected_payment_date(DUE, p) == DUE


def test_usually_pays_late() -> None:
    p = payment_pattern(history(3, 5, 4, 4))
    assert p.kind is PatternKind.LATE
    assert p.average_days_late == Decimal("4.0")
    assert p.median_days_late == 4
    assert p.on_time_share == Decimal("0.00")
    assert p.typical_days == 4
    assert expected_payment_date(DUE, p) == DUE + timedelta(days=4)


def test_on_time_within_a_day() -> None:
    p = payment_pattern(history(0, 1, -1, 0))
    assert p.kind is PatternKind.ON_TIME
    assert p.on_time_share == Decimal("0.75")


def test_early_payer() -> None:
    p = payment_pattern(history(-3, -2, -4))
    assert p.kind is PatternKind.EARLY
    assert p.typical_days == -3


def test_only_recent_window_counts() -> None:
    old = history(*([60] * 10))
    recent = [
        Settled(DUE + timedelta(days=400 + n), DUE + timedelta(days=400 + n + 2)) for n in range(3)
    ]
    p = payment_pattern(old + recent, window=3)
    assert p.average_days_late == Decimal("2.0")
    assert p.sample_size == 3


def test_half_day_rounds_half_up() -> None:
    p = payment_pattern(history(1, 2, 2, 2))
    assert p.average_days_late == Decimal("1.8")
    assert p.typical_days == 2
