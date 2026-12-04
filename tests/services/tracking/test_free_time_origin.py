"""Origin detention clock: empty picked up at the depot until the laden gate-in at the port."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.tracking_constants import EmptyIndicator, EventClassifier, FreeTimeKind, LocationRole
from app.services.tracking.analysis import TrackedEvent
from app.services.tracking.free_time import (
    alert_key,
    end_of_day,
    free_time_clocks,
    governing_clock,
    plan_free_time_alerts,
)

PICKED = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
SID = uuid.UUID("01900000-0000-7000-8000-000000000259")
O = LocationRole.ORIGIN  # noqa: E741


def ev(
    code: str,
    at: datetime,
    *,
    container: str | None = "SYNU1234567",
    empty: EmptyIndicator | None = None,
    role: LocationRole = O,
    cls: EventClassifier = EventClassifier.ACT,
) -> TrackedEvent:
    return TrackedEvent(
        key=f"{code}{at.isoformat()}{container}{role}",
        event_code=code,
        classifier=cls,
        event_at=at,
        role=role,
        container_number=container,
        empty=empty,
    )


def pick(at: datetime = PICKED, **kw: object) -> TrackedEvent:
    return ev("PICK", at, empty=EmptyIndicator.EMPTY, **kw)  # type: ignore[arg-type]


def test_ac1_origin_clock_running() -> None:
    (clock,) = free_time_clocks([pick()], free_days_destination=None, free_days_origin=5)
    assert clock.kind is FreeTimeKind.ORIGIN_DETENTION
    assert clock.starts_at == PICKED
    assert clock.last_free_day == date(2026, 12, 5)  # D + 4
    assert clock.expires_at == end_of_day(date(2026, 12, 5))
    assert clock.running
    assert clock.free_days == 5
    assert clock.days_left(datetime(2026, 12, 3, 12, tzinfo=UTC)) == 2


def test_ac2_gate_in_stops_and_destination_unchanged() -> None:
    gate_in = ev("GTIN", PICKED + timedelta(days=2), empty=EmptyIndicator.LADEN)
    discharged = ev("DISC", PICKED + timedelta(days=30), role=LocationRole.DESTINATION)
    clocks = free_time_clocks(
        [pick(), gate_in, discharged], free_days_destination=3, free_days_origin=5
    )
    origin = next(c for c in clocks if c.kind is FreeTimeKind.ORIGIN_DETENTION)
    assert origin.stopped_at == gate_in.event_at
    assert not origin.running
    plain = free_time_clocks([discharged], free_days_destination=3)
    assert [c for c in clocks if c.kind is not FreeTimeKind.ORIGIN_DETENTION] == plain


@pytest.mark.parametrize(
    ("free_days", "last"), [(1, date(2026, 12, 1)), (5, date(2026, 12, 5)), (0, date(2026, 11, 30))]
)
def test_day_one_is_the_pickup_day(free_days: int, last: date) -> None:
    (clock,) = free_time_clocks([pick()], free_days_destination=None, free_days_origin=free_days)
    assert clock.last_free_day == last


def test_no_clock_without_free_days_or_pickup() -> None:
    assert free_time_clocks([pick()], free_days_destination=None) == []
    assert free_time_clocks([], free_days_destination=None, free_days_origin=5) == []


def test_estimates_laden_pickups_and_destination_events_do_not_start_it() -> None:
    events = [
        pick(cls=EventClassifier.EST),
        ev("PICK", PICKED, empty=EmptyIndicator.LADEN),
        pick(role=LocationRole.DESTINATION),
    ]
    assert free_time_clocks(events, free_days_destination=None, free_days_origin=5) == []


def test_empty_gate_out_starts_it_and_gate_in_before_pickup_is_ignored() -> None:
    early = ev("GTIN", PICKED - timedelta(days=1), empty=EmptyIndicator.LADEN)
    out = ev("GTOT", PICKED, empty=EmptyIndicator.EMPTY)
    (clock,) = free_time_clocks([early, out], free_days_destination=None, free_days_origin=2)
    assert clock.starts_at == PICKED
    assert clock.running


def test_each_container_has_its_own_origin_clock() -> None:
    events = [pick(container="A"), pick(PICKED + timedelta(days=1), container="B")]
    clocks = free_time_clocks(events, free_days_destination=None, free_days_origin=3)
    assert [(c.container_number, c.last_free_day) for c in clocks] == [
        ("A", date(2026, 12, 3)),
        ("B", date(2026, 12, 4)),
    ]
    assert governing_clock(clocks).container_number == "A"  # type: ignore[union-attr]


def test_ac5_alert_plan_48_24_expiry_with_container_in_the_key() -> None:
    clocks = free_time_clocks([pick()], free_days_destination=None, free_days_origin=5)
    expires = end_of_day(date(2026, 12, 5))
    plan = plan_free_time_alerts(SID, clocks, now=PICKED)
    assert [(p.hours_before, p.due_at) for p in plan] == [
        (48, expires - timedelta(hours=48)),
        (24, expires - timedelta(hours=24)),
        (0, expires),
    ]
    key = plan[0].dedupe_key
    assert ":origin_detention:SYNU1234567:" in key
    assert key == alert_key(SID, clocks[0], 48)
    again = plan_free_time_alerts(SID, clocks, now=PICKED)
    assert [p.dedupe_key for p in again] == [p.dedupe_key for p in plan]


def test_other_container_gets_another_key() -> None:
    a, b = (
        free_time_clocks([pick(container=n)], free_days_destination=None, free_days_origin=5)[0]
        for n in ("A", "B")
    )
    assert alert_key(SID, a, 48) != alert_key(SID, b, 48)
