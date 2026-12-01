"""Pure tracking analysis: milestones, schedule and alerts from DCSA event streams."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.shipment_constants import MilestoneCode
from app.core.tracking_constants import (
    EmptyIndicator,
    EventClassifier,
    LocationRole,
    TrackingAlertKind,
)
from app.services.tracking.analysis import (
    ShipmentView,
    Thresholds,
    TrackedEvent,
    detect_alerts,
    hours,
    milestones_from,
    resolve_role,
    same_vessel,
    schedule_from,
)

T0 = datetime(2031, 3, 10, 12, 0, tzinfo=UTC)
ORIG, X, D = LocationRole.ORIGIN, LocationRole.TRANSSHIPMENT, LocationRole.DESTINATION
ACT, EST = EventClassifier.ACT, EventClassifier.EST

_n = 0


def ev(
    code: str,
    at: datetime,
    role: LocationRole = ORIG,
    cls: EventClassifier = ACT,
    *,
    loc: str | None = None,
    vessel: str | None = None,
    imo: str | None = None,
    voyage: str | None = None,
    container: str | None = "CSQU3054383",
    empty: EmptyIndicator | None = None,
) -> TrackedEvent:
    global _n
    _n += 1
    default_loc = {ORIG: "INNSA", X: "AEJEA", D: "DEHAM"}.get(role)
    return TrackedEvent(
        key=f"e{_n}",
        event_code=code,
        classifier=cls,
        event_at=at,
        role=role,
        location=loc or default_loc,
        vessel_name=vessel,
        vessel_imo=imo,
        voyage_no=voyage,
        container_number=container,
        empty=empty,
    )


VIEW = ShipmentView(
    pol="INNSA",
    pod="DEHAM",
    etd=T0,
    eta=T0 + timedelta(days=21),
    booked_vessel_name="SYNTHETIC STAR",
    booked_voyage_no="612W",
)


# ---------------------------------------------------------------- roles


@pytest.mark.parametrize(
    ("role", "loc", "expected"),
    [
        (LocationRole.UNKNOWN, "INNSA", ORIG),
        (LocationRole.UNKNOWN, "DEHAM", D),
        (LocationRole.UNKNOWN, "AEJEA", X),
        (LocationRole.UNKNOWN, None, LocationRole.UNKNOWN),
        (D, "INNSA", D),
    ],
)
def test_resolve_role(role: LocationRole, loc: str | None, expected: LocationRole) -> None:
    assert resolve_role(role, loc, pol="INNSA", pod="DEHAM") is expected


def test_resolve_role_without_ports_stays_unknown() -> None:
    assert (
        resolve_role(LocationRole.UNKNOWN, "AEJEA", pol=None, pod="DEHAM") is LocationRole.UNKNOWN
    )


# ---------------------------------------------------------------- milestones


def test_full_voyage_produces_every_milestone() -> None:
    events = [
        ev("GTOT", T0 - timedelta(days=5), empty=EmptyIndicator.EMPTY),
        ev("STUF", T0 - timedelta(days=4)),
        ev("GTIN", T0 - timedelta(days=3), empty=EmptyIndicator.LADEN),
        ev("LOAD", T0 - timedelta(hours=6)),
        ev("DEPA", T0),
        ev("ARRI", T0 + timedelta(days=8), X),
        ev("ARRI", T0 + timedelta(days=20), D),
        ev("DISC", T0 + timedelta(days=21), D),
        ev("DROP", T0 + timedelta(days=25), D),
    ]
    got = {m.code: m for m in milestones_from(events)}
    assert set(got) == {
        MilestoneCode.EMPTY_PICKUP,
        MilestoneCode.STUFFED,
        MilestoneCode.GATE_IN,
        MilestoneCode.LOADED,
        MilestoneCode.SAILED,
        MilestoneCode.TRANSHIPMENT,
        MilestoneCode.ARRIVED,
        MilestoneCode.DISCHARGED,
        MilestoneCode.DELIVERED,
    }
    assert got[MilestoneCode.SAILED].actual_at == T0
    assert got[MilestoneCode.SAILED].location == "INNSA"
    assert got[MilestoneCode.ARRIVED].actual_at == T0 + timedelta(days=20)


def test_empty_gate_out_is_not_a_gate_in_and_laden_gate_in_is() -> None:
    got = {m.code for m in milestones_from([ev("GTIN", T0, empty=EmptyIndicator.EMPTY)])}
    assert MilestoneCode.GATE_IN not in got


def test_earliest_actual_wins_across_containers() -> None:
    events = [ev("DEPA", T0 + timedelta(days=7), container="B"), ev("DEPA", T0, container="A")]
    (sailed,) = [m for m in milestones_from(events) if m.code is MilestoneCode.SAILED]
    assert sailed.actual_at == T0


def test_estimates_become_planned_times_until_actual() -> None:
    events = [
        ev("DEPA", T0, cls=EST),
        ev("DEPA", T0 + timedelta(days=1), cls=EST),
        ev("ARRI", T0 + timedelta(days=21), D, EST),
    ]
    got = {m.code: m for m in milestones_from(events)}
    # The last estimate received wins.
    assert got[MilestoneCode.SAILED].planned_at == T0 + timedelta(days=1)
    assert got[MilestoneCode.SAILED].actual_at is None
    assert got[MilestoneCode.ARRIVED].planned_at == T0 + timedelta(days=21)
    got = {m.code: m for m in milestones_from([*events, ev("DEPA", T0 + timedelta(days=2))])}
    assert got[MilestoneCode.SAILED].actual_at == T0 + timedelta(days=2)
    assert got[MilestoneCode.SAILED].planned_at is None


# ---------------------------------------------------------------- schedule


def test_schedule_prefers_actuals_then_latest_estimates() -> None:
    events = [
        ev("DEPA", T0, cls=EST),
        ev("LOAD", T0 - timedelta(hours=3), vessel="SYNTHETIC STAR", voyage="612W"),
        ev("ARRI", T0 + timedelta(days=20), D, EST),
        ev("ARRI", T0 + timedelta(days=22), D, EST),
    ]
    s = schedule_from(events)
    assert (s.etd, s.etd_actual) == (T0, False)
    assert (s.eta, s.eta_actual) == (T0 + timedelta(days=22), False)
    assert (s.vessel_name, s.voyage_no) == ("SYNTHETIC STAR", "612W")
    s = schedule_from([*events, ev("DEPA", T0 + timedelta(hours=2), vessel="OTHER")])
    assert (s.etd, s.etd_actual, s.vessel_name) == (T0 + timedelta(hours=2), True, "OTHER")


def test_empty_stream_has_no_schedule() -> None:
    s = schedule_from([])
    assert (s.etd, s.eta, s.vessel_name) == (None, None, None)


# ---------------------------------------------------------------- alerts


def kinds(alerts: list) -> list[TrackingAlertKind]:  # type: ignore[type-arg]
    return [a.kind for a in alerts]


def test_first_departure_and_arrival_alert_once() -> None:
    dep = ev("DEPA", T0, vessel="SYNTHETIC STAR", voyage="612W")
    assert kinds(detect_alerts(VIEW, [], [dep], now=T0)) == [TrackingAlertKind.DEPARTED]
    # A later container's departure is not a new departure.
    again = ev("DEPA", T0 + timedelta(hours=1), vessel="SYNTHETIC STAR", voyage="612W")
    assert detect_alerts(VIEW, [dep], [again], now=T0) == []
    arr = ev("ARRI", T0 + timedelta(days=21), D)
    assert kinds(detect_alerts(VIEW, [dep], [arr], now=T0 + timedelta(days=21))) == [
        TrackingAlertKind.ARRIVED
    ]


@pytest.mark.parametrize(
    ("vessel", "voyage", "imo", "rolled"),
    [
        ("SYNTHETIC STAR", "612W", None, False),
        ("synthetic  star", "612W", None, False),
        ("SYNTHETIC STAR", "613W", None, True),
        ("OTHER VESSEL", "101E", None, True),
        (None, None, None, False),
        ("SYNTHETIC STAR", None, None, False),
    ],
)
def test_rolled_container_detection(
    vessel: str | None, voyage: str | None, imo: str | None, rolled: bool
) -> None:
    e = ev("LOAD", T0, vessel=vessel, voyage=voyage, imo=imo, cls=EST)
    alerts = detect_alerts(VIEW, [], [e], now=T0)
    assert (TrackingAlertKind.ROLLED in kinds(alerts)) is rolled


def test_rolled_compares_imo_when_both_sides_have_it() -> None:
    view = ShipmentView(booked_vessel_name="STAR", booked_vessel_imo="9000001")
    same = ev("DEPA", T0, vessel="RENAMED", imo="9000001")
    other = ev("DEPA", T0, vessel="STAR", imo="9000002")
    assert TrackingAlertKind.ROLLED not in kinds(detect_alerts(view, [], [same], now=T0))
    assert TrackingAlertKind.ROLLED in kinds(detect_alerts(view, [], [other], now=T0))


def test_rolled_needs_a_booked_vessel_and_alerts_once_per_vessel() -> None:
    e1 = ev("LOAD", T0, vessel="OTHER", voyage="1", cls=EST)
    e2 = ev("DEPA", T0, vessel="OTHER", voyage="1", cls=EST)
    assert detect_alerts(ShipmentView(), [], [e1], now=T0) == []
    rolled = [
        a for a in detect_alerts(VIEW, [], [e1, e2], now=T0) if a.kind is TrackingAlertKind.ROLLED
    ]
    assert len(rolled) == 1
    assert rolled[0].data["new_vessel"] == "OTHER"
    assert rolled[0].data["booked_vessel"] == "SYNTHETIC STAR"


@pytest.mark.parametrize(
    ("slip", "alert"),
    [
        (timedelta(hours=23), False),
        (timedelta(hours=24), True),
        (timedelta(days=4), True),
        (timedelta(hours=-30), False),
    ],
)
def test_eta_slip_threshold(slip: timedelta, alert: bool) -> None:
    est = ev("ARRI", VIEW.eta + slip, D, EST)  # type: ignore[operator]
    alerts = detect_alerts(VIEW, [], [est], now=T0)
    hits = [a for a in alerts if a.kind is TrackingAlertKind.ETA_SLIP]
    assert bool(hits) is alert
    if alert:
        assert hits[0].data["hours"] == hours(slip)


def test_eta_slip_threshold_is_configurable() -> None:
    est = ev("ARRI", VIEW.eta + timedelta(hours=10), D, EST)  # type: ignore[operator]
    t = Thresholds(eta_slip=timedelta(hours=6))
    assert TrackingAlertKind.ETA_SLIP in kinds(detect_alerts(VIEW, [], [est], now=T0, thresholds=t))


def test_no_eta_slip_after_arrival_or_without_a_previous_eta() -> None:
    arrived = ev("ARRI", T0 + timedelta(days=20), D)
    est = ev("ARRI", T0 + timedelta(days=30), D, EST)
    assert TrackingAlertKind.ETA_SLIP not in kinds(detect_alerts(VIEW, [arrived], [est], now=T0))
    assert detect_alerts(ShipmentView(), [], [est], now=T0) == []


def test_etd_slip_only_before_departure() -> None:
    est = ev("DEPA", T0 + timedelta(days=2), cls=EST)
    assert TrackingAlertKind.ETD_SLIP in kinds(detect_alerts(VIEW, [], [est], now=T0))
    departed = ev("DEPA", T0)
    assert TrackingAlertKind.ETD_SLIP not in kinds(detect_alerts(VIEW, [departed], [est], now=T0))


def test_transshipment_dwell() -> None:
    arrived = ev("DISC", T0, X)
    t = Thresholds(transshipment_dwell=timedelta(days=5))
    assert detect_alerts(VIEW, [], [arrived], now=T0 + timedelta(days=4), thresholds=t) == []
    alerts = detect_alerts(VIEW, [], [arrived], now=T0 + timedelta(days=6), thresholds=t)
    assert kinds(alerts) == [TrackingAlertKind.TRANSSHIPMENT_DELAY]
    assert alerts[0].data == {"location": "AEJEA", "since": T0.isoformat(), "days": 6}
    moved = ev("LOAD", T0 + timedelta(days=3), X)
    assert detect_alerts(VIEW, [arrived], [moved], now=T0 + timedelta(days=9), thresholds=t) == []


def test_dedupe_keys_are_stable() -> None:
    e = ev("ARRI", VIEW.eta + timedelta(days=2), D, EST)  # type: ignore[operator]
    a1 = detect_alerts(VIEW, [], [e], now=T0)
    a2 = detect_alerts(VIEW, [], [e], now=T0 + timedelta(hours=1))
    assert [a.dedupe_key for a in a1] == [a.dedupe_key for a in a2]


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (("X", None), ("x", None), True),
        (("X", "1"), ("Y", "1"), True),
        (("X", "1"), ("X", "2"), False),
        ((None, None), ("X", None), None),
    ],
)
def test_same_vessel(
    a: tuple[str | None, str | None], b: tuple[str | None, str | None], expected: bool | None
) -> None:
    assert same_vessel(a[0], a[1], b[0], b[1]) is expected
