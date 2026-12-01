"""What a stream of DCSA tracking events means for a shipment. Pure: no I/O, no clock.

- `resolve_role`: origin / transshipment / destination for events whose provider didn't say.
- `milestones_from`: shipment milestones (actual and planned times) implied by the events.
- `schedule_from`: the latest ETD / ETA and the vessel carrying the cargo.
- `detect_alerts`: departures and arrivals, rolled containers, ETD/ETA slips beyond a threshold,
  transshipment dwell beyond a threshold.

Events are given in the order they were received; for estimates, the last one received wins.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.core.shipment_constants import MilestoneCode
from app.core.tracking_constants import (
    EmptyIndicator,
    EquipmentEventCode,
    EventClassifier,
    LocationRole,
    TrackingAlertKind,
    TransportEventCode,
)

ACT = EventClassifier.ACT
DEPA, ARRI = TransportEventCode.DEPA.value, TransportEventCode.ARRI.value
LOAD, DISC = EquipmentEventCode.LOAD.value, EquipmentEventCode.DISC.value
GTIN, GTOT = EquipmentEventCode.GTIN.value, EquipmentEventCode.GTOT.value
STUF, DROP = EquipmentEventCode.STUF.value, EquipmentEventCode.DROP.value


@dataclass(frozen=True)
class TrackedEvent:
    key: str
    event_code: str
    classifier: EventClassifier
    event_at: datetime
    role: LocationRole = LocationRole.UNKNOWN
    location: str | None = None
    vessel_name: str | None = None
    vessel_imo: str | None = None
    voyage_no: str | None = None
    container_number: str | None = None
    empty: EmptyIndicator | None = None

    @property
    def actual(self) -> bool:
        return self.classifier is ACT

    @property
    def laden(self) -> bool:
        return self.empty is not EmptyIndicator.EMPTY


@dataclass(frozen=True)
class Thresholds:
    eta_slip: timedelta = timedelta(hours=24)
    etd_slip: timedelta = timedelta(hours=24)
    transshipment_dwell: timedelta = timedelta(days=5)


@dataclass(frozen=True)
class ShipmentView:
    """What we already know about the shipment (from its current booking and dates)."""

    pol: str | None = None
    pod: str | None = None
    etd: datetime | None = None
    eta: datetime | None = None
    booked_vessel_name: str | None = None
    booked_vessel_imo: str | None = None
    booked_voyage_no: str | None = None


@dataclass(frozen=True)
class MilestoneUpdate:
    code: MilestoneCode
    actual_at: datetime | None = None
    planned_at: datetime | None = None
    location: str | None = None


@dataclass(frozen=True)
class Schedule:
    etd: datetime | None = None
    eta: datetime | None = None
    eta_actual: bool = False
    etd_actual: bool = False
    vessel_name: str | None = None
    vessel_imo: str | None = None
    voyage_no: str | None = None


@dataclass(frozen=True)
class Alert:
    kind: TrackingAlertKind
    # Stable per occurrence: the same rolled container or the same slip never alerts twice.
    dedupe_key: str
    data: dict[str, Any] = field(default_factory=dict)


def resolve_role(
    role: LocationRole, location: str | None, *, pol: str | None, pod: str | None
) -> LocationRole:
    if role is not LocationRole.UNKNOWN or location is None:
        return role
    if pol and location == pol:
        return LocationRole.ORIGIN
    if pod and location == pod:
        return LocationRole.DESTINATION
    if pol and pod:
        return LocationRole.TRANSSHIPMENT
    return LocationRole.UNKNOWN


def _first_actual(
    events: Iterable[TrackedEvent],
    codes: set[str],
    role: LocationRole,
    *,
    laden: bool | None = None,
) -> TrackedEvent | None:
    found = [
        e
        for e in events
        if e.actual
        and e.event_code in codes
        and e.role is role
        and (laden is None or e.laden == laden)
    ]
    return min(found, key=lambda e: e.event_at) if found else None


def _last_estimate(
    events: Sequence[TrackedEvent], code: str, role: LocationRole
) -> TrackedEvent | None:
    found = [e for e in events if not e.actual and e.event_code == code and e.role is role]
    return found[-1] if found else None


# (milestone, event codes, role, laden?) for actual times.
_ACTUAL_RULES: tuple[tuple[MilestoneCode, set[str], LocationRole, bool | None], ...] = (
    (MilestoneCode.EMPTY_PICKUP, {GTOT}, LocationRole.ORIGIN, False),
    (MilestoneCode.STUFFED, {STUF}, LocationRole.ORIGIN, None),
    (MilestoneCode.GATE_IN, {GTIN}, LocationRole.ORIGIN, True),
    (MilestoneCode.LOADED, {LOAD}, LocationRole.ORIGIN, None),
    (MilestoneCode.SAILED, {DEPA}, LocationRole.ORIGIN, None),
    (MilestoneCode.TRANSHIPMENT, {ARRI, DISC}, LocationRole.TRANSSHIPMENT, None),
    (MilestoneCode.ARRIVED, {ARRI}, LocationRole.DESTINATION, None),
    (MilestoneCode.DISCHARGED, {DISC}, LocationRole.DESTINATION, None),
    (MilestoneCode.DELIVERED, {DROP}, LocationRole.DESTINATION, None),
)


def milestones_from(events: Sequence[TrackedEvent]) -> list[MilestoneUpdate]:
    """Actual milestones (earliest actual event, so one late container doesn't move them) and
    planned SAILED / ARRIVED times from the latest estimates while not yet actual."""
    out: list[MilestoneUpdate] = []
    actual_codes: set[MilestoneCode] = set()
    for code, codes, role, laden in _ACTUAL_RULES:
        hit = _first_actual(events, codes, role, laden=laden)
        if hit is not None:
            actual_codes.add(code)
            out.append(MilestoneUpdate(code, actual_at=hit.event_at, location=hit.location))
    for code, event_code, role in (
        (MilestoneCode.SAILED, DEPA, LocationRole.ORIGIN),
        (MilestoneCode.ARRIVED, ARRI, LocationRole.DESTINATION),
    ):
        if code in actual_codes:
            continue
        est = _last_estimate(events, event_code, role)
        if est is not None:
            out.append(MilestoneUpdate(code, planned_at=est.event_at, location=est.location))
    return out


def schedule_from(events: Sequence[TrackedEvent]) -> Schedule:
    departed = _first_actual(events, {DEPA}, LocationRole.ORIGIN)
    arrived = _first_actual(events, {ARRI}, LocationRole.DESTINATION)
    etd_est = _last_estimate(events, DEPA, LocationRole.ORIGIN)
    eta_est = _last_estimate(events, ARRI, LocationRole.DESTINATION)
    carrier = [
        e
        for e in events
        if e.role is LocationRole.ORIGIN
        and e.event_code in (DEPA, LOAD)
        and (e.vessel_name or e.vessel_imo)
    ]
    # The vessel the cargo actually left on, else the latest planned one.
    vessel = next((e for e in reversed(carrier) if e.actual), carrier[-1] if carrier else None)
    return Schedule(
        etd=departed.event_at if departed else (etd_est.event_at if etd_est else None),
        etd_actual=departed is not None,
        eta=arrived.event_at if arrived else (eta_est.event_at if eta_est else None),
        eta_actual=arrived is not None,
        vessel_name=vessel.vessel_name if vessel else None,
        vessel_imo=vessel.vessel_imo if vessel else None,
        voyage_no=vessel.voyage_no if vessel else None,
    )


def _norm(value: str | None) -> str:
    return " ".join((value or "").upper().split())


def same_vessel(
    name: str | None, imo: str | None, other_name: str | None, other_imo: str | None
) -> bool | None:
    """True/False when comparable; None when either side names no vessel."""
    if imo and other_imo:
        return imo.strip() == other_imo.strip()
    if name and other_name:
        return _norm(name) == _norm(other_name)
    return None


def hours(delta: timedelta) -> int:
    return math.ceil(delta.total_seconds() / 3600)


def detect_alerts(
    view: ShipmentView,
    before: Sequence[TrackedEvent],
    new: Sequence[TrackedEvent],
    *,
    now: datetime,
    thresholds: Thresholds = Thresholds(),
) -> list[Alert]:
    alerts: list[Alert] = []
    every = [*before, *new]

    # Departure and arrival: the first actual one only.
    for kind, code, role in (
        (TrackingAlertKind.DEPARTED, DEPA, LocationRole.ORIGIN),
        (TrackingAlertKind.ARRIVED, ARRI, LocationRole.DESTINATION),
    ):
        if _first_actual(before, {code}, role) is None:
            hit = _first_actual(new, {code}, role)
            if hit is not None:
                alerts.append(
                    Alert(
                        kind,
                        f"{kind.value}:{hit.event_at.isoformat()}",
                        {
                            "at": hit.event_at.isoformat(),
                            "location": hit.location,
                            "vessel_name": hit.vessel_name,
                        },
                    )
                )

    # Rolled: cargo loaded on, or planned for, another vessel/voyage than the one booked.
    if view.booked_vessel_name or view.booked_vessel_imo:
        rolled_seen: set[str] = set()
        for e in new:
            if e.role is not LocationRole.ORIGIN or e.event_code not in (DEPA, LOAD):
                continue
            same = same_vessel(
                e.vessel_name, e.vessel_imo, view.booked_vessel_name, view.booked_vessel_imo
            )
            voyage_changed = (
                same is True
                and bool(e.voyage_no and view.booked_voyage_no)
                and _norm(e.voyage_no) != _norm(view.booked_voyage_no)
            )
            if same is False or voyage_changed:
                key = f"rolled:{e.container_number or 'all'}:{_norm(e.vessel_imo or e.vessel_name)}:{_norm(e.voyage_no)}"
                if key in rolled_seen:
                    continue
                rolled_seen.add(key)
                alerts.append(
                    Alert(
                        TrackingAlertKind.ROLLED,
                        key,
                        {
                            "container_number": e.container_number,
                            "booked_vessel": view.booked_vessel_name,
                            "booked_voyage": view.booked_voyage_no,
                            "new_vessel": e.vessel_name,
                            "new_voyage": e.voyage_no,
                            "event_at": e.event_at.isoformat(),
                            "actual": e.actual,
                        },
                    )
                )

    # ETD / ETA slips against what the shipment had before these events.
    departed_before = _first_actual(every, {DEPA}, LocationRole.ORIGIN) is not None
    for kind, code, role, previous, threshold, skip in (
        (
            TrackingAlertKind.ETD_SLIP,
            DEPA,
            LocationRole.ORIGIN,
            view.etd,
            thresholds.etd_slip,
            departed_before,
        ),
        (
            TrackingAlertKind.ETA_SLIP,
            ARRI,
            LocationRole.DESTINATION,
            view.eta,
            thresholds.eta_slip,
            _first_actual(every, {ARRI}, LocationRole.DESTINATION) is not None,
        ),
    ):
        est = _last_estimate(new, code, role)
        if skip or est is None or previous is None:
            continue
        slip = est.event_at - previous
        if slip >= threshold:
            alerts.append(
                Alert(
                    kind,
                    f"{kind.value}:{est.event_at.isoformat()}",
                    {
                        "from": previous.isoformat(),
                        "to": est.event_at.isoformat(),
                        "hours": hours(slip),
                    },
                )
            )

    # Transshipment dwell: arrived/discharged at a hub and not moved on within the threshold.
    hubs: dict[str, TrackedEvent] = {}
    for e in every:
        if e.actual and e.role is LocationRole.TRANSSHIPMENT and e.event_code in (ARRI, DISC):
            loc = e.location or "?"
            if loc not in hubs or e.event_at < hubs[loc].event_at:
                hubs[loc] = e
    for loc, arrived_at in hubs.items():
        moved_on = any(
            e.actual
            and e.role is LocationRole.TRANSSHIPMENT
            and (e.location or "?") == loc
            and e.event_code in (LOAD, DEPA)
            and e.event_at >= arrived_at.event_at
            for e in every
        )
        dwell = now - arrived_at.event_at
        if not moved_on and dwell >= thresholds.transshipment_dwell:
            alerts.append(
                Alert(
                    TrackingAlertKind.TRANSSHIPMENT_DELAY,
                    f"transshipment_delay:{loc}:{arrived_at.event_at.isoformat()}",
                    {
                        "location": None if loc == "?" else loc,
                        "since": arrived_at.event_at.isoformat(),
                        "days": int(dwell.total_seconds() // 86400),
                    },
                )
            )
    return alerts
