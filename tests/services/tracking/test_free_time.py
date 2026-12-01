"""Free time at destination (demurrage / combined D&D) and the alert timer plan."""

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

DISCHARGED = datetime(2031, 4, 1, 15, 30, tzinfo=UTC)
SID = uuid.UUID("01900000-0000-7000-8000-000000000001")
D = LocationRole.DESTINATION


def ev(
    code: str,
    at: datetime,
    *,
    container: str | None = "CSQU3054383",
    empty: EmptyIndicator | None = None,
    role: LocationRole = D,
    cls: EventClassifier = EventClassifier.ACT,
) -> TrackedEvent:
    return TrackedEvent(
        key=f"{code}{at.isoformat()}{container}",
        event_code=code,
        classifier=cls,
        event_at=at,
        role=role,
        container_number=container,
        empty=empty,
    )


@pytest.mark.parametrize(
    ("free_days", "last_free_day"),
    [(1, date(2031, 4, 1)), (5, date(2031, 4, 5)), (14, date(2031, 4, 14)), (0, date(2031, 3, 31))],
)
def test_combined_free_time_counts_the_discharge_day_as_day_one(
    free_days: int, last_free_day: date
) -> None:
    (clock,) = free_time_clocks([ev("DISC", DISCHARGED)], free_days_destination=free_days)
    assert clock.kind is FreeTimeKind.COMBINED
    assert clock.last_free_day == last_free_day
    assert clock.expires_at == end_of_day(last_free_day)
    assert clock.starts_at == DISCHARGED
    assert clock.running


def test_arrival_stands_in_for_discharge() -> None:
    (clock,) = free_time_clocks([ev("ARRI", DISCHARGED)], free_days_destination=3)
    assert clock.last_free_day == date(2031, 4, 3)


def test_no_discharge_no_clock_and_estimates_dont_count() -> None:
    assert free_time_clocks([], free_days_destination=5) == []
    est = ev("DISC", DISCHARGED, cls=EventClassifier.EST)
    assert free_time_clocks([est], free_days_destination=5) == []
    assert free_time_clocks([ev("DISC", DISCHARGED)], free_days_destination=None) == []


def test_empty_return_stops_the_combined_clock_full_out_does_not() -> None:
    events = [
        ev("DISC", DISCHARGED),
        ev("GTOT", DISCHARGED + timedelta(days=2), empty=EmptyIndicator.LADEN),
    ]
    (clock,) = free_time_clocks(events, free_days_destination=5)
    assert clock.running
    events.append(ev("GTIN", DISCHARGED + timedelta(days=4), empty=EmptyIndicator.EMPTY))
    (clock,) = free_time_clocks(events, free_days_destination=5)
    assert clock.stopped_at == DISCHARGED + timedelta(days=4)
    assert governing_clock([clock]) is None


def test_provider_last_free_day_is_demurrage_and_stops_at_full_out() -> None:
    lfd = {"csqu3054383": date(2031, 4, 4)}
    clocks = free_time_clocks(
        [ev("DISC", DISCHARGED)], free_days_destination=7, provider_last_free_days=lfd
    )
    kinds = {c.kind: c for c in clocks}
    assert kinds[FreeTimeKind.DEMURRAGE].last_free_day == date(2031, 4, 4)
    assert kinds[FreeTimeKind.COMBINED].last_free_day == date(2031, 4, 7)
    assert governing_clock(clocks) is kinds[FreeTimeKind.DEMURRAGE]
    out = ev("GTOT", DISCHARGED + timedelta(days=1), empty=EmptyIndicator.LADEN)
    clocks = free_time_clocks(
        [ev("DISC", DISCHARGED), out], free_days_destination=7, provider_last_free_days=lfd
    )
    assert governing_clock(clocks).kind is FreeTimeKind.COMBINED  # type: ignore[union-attr]


def test_provider_lfd_without_events_still_makes_a_clock() -> None:
    (clock,) = free_time_clocks(
        [], free_days_destination=None, provider_last_free_days={"CSQU3054383": date(2031, 4, 9)}
    )
    assert clock.kind is FreeTimeKind.DEMURRAGE
    assert clock.starts_at is None


def test_each_container_has_its_own_clock_and_the_earliest_governs() -> None:
    events = [
        ev("DISC", DISCHARGED, container="A"),
        ev("DISC", DISCHARGED + timedelta(days=2), container="B"),
    ]
    clocks = free_time_clocks(events, free_days_destination=3)
    assert [c.container_number for c in clocks] == ["A", "B"]
    assert governing_clock(clocks).container_number == "A"  # type: ignore[union-attr]


def test_shipment_level_events_apply_to_every_container() -> None:
    events = [
        ev("ARRI", DISCHARGED, container=None),
        ev("GTIN", DISCHARGED, container="A", empty=EmptyIndicator.EMPTY),
    ]
    (clock,) = free_time_clocks(events, free_days_destination=2)
    assert clock.container_number == "A"
    assert clock.starts_at == DISCHARGED


def test_days_left() -> None:
    (clock,) = free_time_clocks([ev("DISC", DISCHARGED)], free_days_destination=5)
    assert clock.days_left(datetime(2031, 4, 3, 23, tzinfo=UTC)) == 2
    assert clock.days_left(datetime(2031, 4, 6, 1, tzinfo=UTC)) == -1


def test_alert_plan_48_24_and_expiry() -> None:
    clocks = free_time_clocks([ev("DISC", DISCHARGED)], free_days_destination=5)
    expires = end_of_day(date(2031, 4, 5))
    plan = plan_free_time_alerts(SID, clocks, now=DISCHARGED)
    assert [(p.hours_before, p.due_at) for p in plan] == [
        (48, expires - timedelta(hours=48)),
        (24, expires - timedelta(hours=24)),
        (0, expires),
    ]
    assert plan[0].dedupe_key == alert_key(SID, clocks[0], 48)
    assert plan[0].dedupe_key.endswith(f":{int(expires.timestamp())}:48h")


def test_alerts_already_past_are_skipped_except_expiry() -> None:
    clocks = free_time_clocks([ev("DISC", DISCHARGED)], free_days_destination=1)
    now = DISCHARGED + timedelta(days=3)
    plan = plan_free_time_alerts(SID, clocks, now=now)
    assert [(p.hours_before, p.due_at) for p in plan] == [(0, now)]


def test_no_plan_when_every_clock_stopped() -> None:
    events = [ev("DISC", DISCHARGED), ev("GTIN", DISCHARGED, empty=EmptyIndicator.EMPTY)]
    assert (
        plan_free_time_alerts(
            SID, free_time_clocks(events, free_days_destination=5), now=DISCHARGED
        )
        == []
    )


def test_a_new_last_free_day_changes_the_keys() -> None:
    a = free_time_clocks(
        [], free_days_destination=None, provider_last_free_days={"A": date(2031, 4, 9)}
    )
    b = free_time_clocks(
        [], free_days_destination=None, provider_last_free_days={"A": date(2031, 4, 11)}
    )
    ka = {p.dedupe_key for p in plan_free_time_alerts(SID, a, now=DISCHARGED)}
    kb = {p.dedupe_key for p in plan_free_time_alerts(SID, b, now=DISCHARGED)}
    assert ka.isdisjoint(kb)
