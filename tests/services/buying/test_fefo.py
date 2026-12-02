"""First expired, first out (ADR 0140 §5): a deterministic order, skips with reasons, and the
shortfall when there isn't enough."""

from __future__ import annotations

import itertools
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.services.buying.fefo import FefoCandidate, SkipReason, fefo_key, plan_fefo

D = Decimal
TODAY = date(2026, 12, 2)
T0 = datetime(2026, 11, 1, tzinfo=UTC)


def lot(
    ref: str,
    free: str,
    *,
    expires: date | None = None,
    made: date | None = None,
    received: datetime = T0,
    held: bool = False,
) -> FefoCandidate:
    return FefoCandidate(
        lot_id=uuid.UUID(int=sum(ord(c) for c in ref)),
        ref=ref,
        expires_on=expires,
        manufactured_on=made,
        received_at=received,
        free=D(free),
        held=held,
    )


def refs(plan_picks: object) -> list[tuple[str, str]]:
    return [(p.ref, format(p.quantity, "f")) for p in plan_picks]  # type: ignore[attr-defined]


def test_oldest_expiry_first_and_partial_last_pick() -> None:
    lots = [
        lot("LOT-C", "100", expires=date(2027, 9, 1)),
        lot("LOT-A", "100", expires=date(2027, 3, 1)),
        lot("LOT-B", "100", expires=date(2027, 6, 1)),
    ]
    plan = plan_fefo(lots, D(150), today=TODAY)
    assert refs(plan.picks) == [("LOT-A", "100"), ("LOT-B", "50")]
    assert (plan.covered, plan.shortfall) == (D(150), D(0))


def test_lots_without_expiry_go_last() -> None:
    lots = [lot("LOT-N", "100"), lot("LOT-E", "100", expires=date(2030, 1, 1))]
    plan = plan_fefo(lots, D(120), today=TODAY)
    assert refs(plan.picks) == [("LOT-E", "100"), ("LOT-N", "20")]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Same expiry: older manufacture first.
        (
            lot("LOT-2", "1", expires=date(2027, 1, 1), made=date(2026, 1, 1)),
            lot("LOT-1", "1", expires=date(2027, 1, 1), made=date(2026, 2, 1)),
        ),
        # Same dates: received earlier first.
        (
            lot("LOT-9", "1", expires=date(2027, 1, 1), received=T0),
            lot("LOT-1", "1", expires=date(2027, 1, 1), received=datetime(2026, 11, 2, tzinfo=UTC)),
        ),
        # Same everything: by reference.
        (lot("LOT-1", "1", expires=date(2027, 1, 1)), lot("LOT-2", "1", expires=date(2027, 1, 1))),
        # A manufacture date beats none.
        (
            lot("LOT-Z", "1", expires=date(2027, 1, 1), made=date(2026, 1, 1)),
            lot("LOT-A", "1", expires=date(2027, 1, 1)),
        ),
    ],
)
def test_ties_are_broken_deterministically(a: FefoCandidate, b: FefoCandidate) -> None:
    assert fefo_key(a) < fefo_key(b)
    for order in itertools.permutations([a, b]):
        plan = plan_fefo(order, D(1), today=TODAY)
        assert [p.ref for p in plan.picks] == [a.ref]


def test_skips_held_expired_short_dated_and_empty_lots() -> None:
    lots = [
        lot("LOT-H", "100", expires=date(2027, 1, 1), held=True),
        lot("LOT-X", "100", expires=date(2026, 12, 1)),
        lot("LOT-S", "100", expires=date(2027, 2, 1)),
        lot("LOT-0", "0", expires=date(2027, 4, 1)),
        lot("LOT-OK", "100", expires=date(2027, 8, 1)),
    ]
    plan = plan_fefo(lots, D(50), today=TODAY, min_expiry=date(2027, 3, 1))
    assert refs(plan.picks) == [("LOT-OK", "50")]
    assert {(s.ref, s.reason) for s in plan.skipped} == {
        ("LOT-H", SkipReason.ON_HOLD),
        ("LOT-X", SkipReason.EXPIRED),
        ("LOT-S", SkipReason.EXPIRES_TOO_SOON),
        ("LOT-0", SkipReason.NOTHING_FREE),
    }


def test_a_lot_expiring_today_is_still_usable() -> None:
    plan = plan_fefo([lot("LOT-T", "5", expires=TODAY)], D(5), today=TODAY)
    assert refs(plan.picks) == [("LOT-T", "5")]


def test_min_expiry_keeps_lots_expiring_on_that_day_and_lots_without_expiry() -> None:
    lots = [lot("LOT-D", "1", expires=date(2027, 3, 1)), lot("LOT-N", "1")]
    plan = plan_fefo(lots, D(2), today=TODAY, min_expiry=date(2027, 3, 1))
    assert refs(plan.picks) == [("LOT-D", "1"), ("LOT-N", "1")]


def test_shortfall_when_stock_runs_out() -> None:
    plan = plan_fefo([lot("LOT-A", "30.5", expires=date(2027, 1, 1))], D(100), today=TODAY)
    assert refs(plan.picks) == [("LOT-A", "30.5")]
    assert (plan.covered, plan.shortfall) == (D("30.5"), D("69.5"))


def test_nothing_to_pick_from() -> None:
    plan = plan_fefo([], D(1), today=TODAY)
    assert (plan.picks, plan.covered, plan.shortfall) == ((), D(0), D(1))


@pytest.mark.parametrize("qty", ["0", "-1"])
def test_quantity_must_be_positive(qty: str) -> None:
    with pytest.raises(ValueError, match="positive"):
        plan_fefo([], D(qty), today=TODAY)


def test_same_stock_same_suggestion_whatever_the_input_order() -> None:
    lots = [
        lot(f"LOT-{i}", str(10 + i), expires=date(2027, 1 + i % 3, 1), made=date(2026, 1 + i, 1))
        for i in range(6)
    ]
    first = plan_fefo(lots, D(40), today=TODAY)
    for order in itertools.islice(itertools.permutations(lots), 50):
        assert plan_fefo(order, D(40), today=TODAY) == first
