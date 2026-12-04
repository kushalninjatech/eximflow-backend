"""What a free-time clock costs once it has run out (demurrage / detention estimate). Pure.

Days over = whole UTC calendar days from the last free day to now (or to when the clock stopped);
0 while still inside free time. Cost so far = days over x the per-diem per container on the freight
quote selected for the shipment (ADR 0355). With no per-diem known the cost is unknown (None),
never zero: we don't guess a tariff.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from app.services.payments.money import round_money
from app.services.tracking.free_time import FreeTimeClock


@dataclass(frozen=True)
class Amount:
    amount: Decimal
    currency: str


@dataclass(frozen=True)
class ClockCost:
    days_over: int
    per_diem: Amount | None
    cost_so_far: Amount | None


def days_over(clock: FreeTimeClock, now: datetime) -> int:
    end = clock.stopped_at or now
    return max(0, (end.astimezone(UTC).date() - clock.last_free_day).days)


def clock_cost(clock: FreeTimeClock, now: datetime, per_diem: Amount | None) -> ClockCost:
    over = days_over(clock, now)
    if per_diem is None:
        return ClockCost(over, None, None)
    cost = round_money(per_diem.amount * over, per_diem.currency)
    return ClockCost(over, per_diem, Amount(cost, per_diem.currency))


def total_cost(costs: Iterable[ClockCost]) -> Amount | None:
    """Sum of the known costs when they share one currency; None when there are none or mixed."""
    known = [c.cost_so_far for c in costs if c.cost_so_far is not None]
    if not known or len({a.currency for a in known}) != 1:
        return None
    return Amount(sum((a.amount for a in known), Decimal(0)), known[0].currency)
