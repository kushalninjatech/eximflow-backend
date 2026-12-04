"""Per-diem cost of free-time clocks (pure)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.core.tracking_constants import FreeTimeKind
from app.services.tracking.free_time import FreeTimeClock, end_of_day
from app.services.tracking.free_time_cost import (
    Amount,
    ClockCost,
    clock_cost,
    days_over,
    total_cost,
)

USD75 = Amount(Decimal("75.00"), "USD")
LAST = date(2026, 12, 5)


def clock(stopped: datetime | None = None, container: str = "SYNU1234567") -> FreeTimeClock:
    return FreeTimeClock(
        FreeTimeKind.ORIGIN_DETENTION,
        container,
        datetime(2026, 12, 1, 6, tzinfo=UTC),
        LAST,
        end_of_day(LAST),
        stopped,
        5,
    )


def test_ac3_cost_so_far_and_total() -> None:
    now = datetime(2026, 12, 8, 9, tzinfo=UTC)
    cost = clock_cost(clock(), now, USD75)
    assert cost == ClockCost(3, USD75, Amount(Decimal("225.00"), "USD"))
    other = clock_cost(clock(container="B"), now, USD75)
    assert total_cost([cost, other]) == Amount(Decimal("450.00"), "USD")


@pytest.mark.parametrize(
    ("now", "over"),
    [
        (datetime(2026, 12, 2, tzinfo=UTC), 0),
        (datetime(2026, 12, 5, 23, 59, tzinfo=UTC), 0),
        (datetime(2026, 12, 6, 0, 0, tzinfo=UTC), 1),
        (datetime(2026, 12, 8, tzinfo=UTC), 3),
    ],
)
def test_days_over_while_running(now: datetime, over: int) -> None:
    assert days_over(clock(), now) == over


def test_stopped_clock_stops_counting() -> None:
    stopped = datetime(2026, 12, 7, 10, tzinfo=UTC)
    assert days_over(clock(stopped), datetime(2026, 12, 20, tzinfo=UTC)) == 2


def test_ac4_unknown_per_diem_is_null_not_zero() -> None:
    cost = clock_cost(clock(), datetime(2026, 12, 9, tzinfo=UTC), None)
    assert (cost.days_over, cost.per_diem, cost.cost_so_far) == (4, None, None)
    assert total_cost([cost]) is None
    assert total_cost([]) is None


def test_inside_free_time_costs_zero_with_known_per_diem() -> None:
    cost = clock_cost(clock(), datetime(2026, 12, 2, tzinfo=UTC), USD75)
    assert cost.cost_so_far == Amount(Decimal("0.00"), "USD")


def test_mixed_currencies_have_no_total() -> None:
    a = ClockCost(1, USD75, Amount(Decimal("75.00"), "USD"))
    b = ClockCost(1, None, Amount(Decimal("60.00"), "EUR"))
    assert total_cost([a, b]) is None


def test_cost_follows_the_currency_minor_unit() -> None:
    jpy = Amount(Decimal("9000"), "JPY")
    cost = clock_cost(clock(), datetime(2026, 12, 7, tzinfo=UTC), jpy)
    assert cost.cost_so_far == Amount(Decimal("18000"), "JPY")
