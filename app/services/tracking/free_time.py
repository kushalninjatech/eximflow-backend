"""Free time at destination (demurrage and detention) and its alert timers. Pure.

Two clocks per container, the safer (earlier) one wins for alerts:

- **Demurrage** (port storage): when the provider reports the terminal's last free day for pickup,
  free time ends at the end of that day (00:00 UTC the next day) and stops counting once the full
  container is gated out (GTOT, laden, at destination).
- **Combined** free time from the booking (`free_days_destination`): counted in calendar days with
  the day of discharge as day 1 (the stricter of the two common conventions, so alerts are never
  late), ending at 00:00 UTC after the last free day; it stops when the empty container is returned
  (GTIN, empty, at destination or inland).

Discharge is the actual DISC at destination, else the actual ARRI there. Days are UTC calendar
days (port-local time zones are not in the reference data yet; alerts start 48 h early).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from app.core.tracking_constants import (
    FREE_TIME_ALERT_HOURS,
    EmptyIndicator,
    EquipmentEventCode,
    FreeTimeKind,
    LocationRole,
    TransportEventCode,
)
from app.services.tracking.analysis import TrackedEvent

_ARRIVAL_SIDE = (LocationRole.DESTINATION, LocationRole.INLAND)


@dataclass(frozen=True)
class FreeTimeClock:
    kind: FreeTimeKind
    container_number: str | None
    starts_at: datetime | None
    last_free_day: date
    expires_at: datetime
    # When the clock stopped (container gated out / empty returned), if it has.
    stopped_at: datetime | None = None
    # Free days the clock was counted from (None for the provider's own last free day).
    free_days: int | None = None

    @property
    def running(self) -> bool:
        return self.stopped_at is None

    def days_left(self, now: datetime) -> int:
        return (self.last_free_day - now.astimezone(UTC).date()).days


@dataclass(frozen=True)
class PlannedFreeTimeAlert:
    due_at: datetime
    hours_before: int
    dedupe_key: str
    clock: FreeTimeClock


def end_of_day(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=UTC)


def _discharge(events: Sequence[TrackedEvent]) -> datetime | None:
    for code in (EquipmentEventCode.DISC.value, TransportEventCode.ARRI.value):
        hits = [
            e.event_at
            for e in events
            if e.actual and e.event_code == code and e.role is LocationRole.DESTINATION
        ]
        if hits:
            return min(hits)
    return None


def _stop(events: Sequence[TrackedEvent], kind: FreeTimeKind) -> datetime | None:
    if kind is FreeTimeKind.ORIGIN_DETENTION:
        return _origin_stop(events)
    if kind is FreeTimeKind.DEMURRAGE:
        code, empty = EquipmentEventCode.GTOT.value, EmptyIndicator.LADEN
    else:
        code, empty = EquipmentEventCode.GTIN.value, EmptyIndicator.EMPTY
    hits = [
        e.event_at
        for e in events
        if e.actual and e.event_code == code and e.empty is empty and e.role in _ARRIVAL_SIDE
    ]
    return min(hits) if hits else None


def free_time_clocks(
    events: Sequence[TrackedEvent],
    *,
    free_days_destination: int | None,
    provider_last_free_days: Mapping[str, date] | None = None,
    free_days_origin: int | None = None,
) -> list[FreeTimeClock]:
    """One to three clocks per container seen in the events (or one for the whole shipment when the
    provider names no containers)."""
    lfds = {k.upper(): v for k, v in (provider_last_free_days or {}).items()}
    by_container: dict[str | None, list[TrackedEvent]] = {}
    for e in events:
        by_container.setdefault(
            e.container_number.upper() if e.container_number else None, []
        ).append(e)
    shared = by_container.pop(None, [])
    groups: dict[str | None, list[TrackedEvent]] = (
        {k: [*v, *shared] for k, v in by_container.items()} if by_container else {None: shared}
    )
    for lfd_number in lfds:
        groups.setdefault(lfd_number, list(shared))

    clocks: list[FreeTimeClock] = []
    for number, group in sorted(groups.items(), key=lambda kv: kv[0] or ""):
        discharged = _discharge(group)
        lfd = lfds.get(number) if number else None
        if lfd is not None:
            clocks.append(
                FreeTimeClock(
                    FreeTimeKind.DEMURRAGE,
                    number,
                    discharged,
                    lfd,
                    end_of_day(lfd),
                    _stop(group, FreeTimeKind.DEMURRAGE),
                )
            )
        if free_days_destination is not None and discharged is not None:
            last = discharged.astimezone(UTC).date() + timedelta(
                days=max(free_days_destination, 1) - 1
            )
            if free_days_destination == 0:
                last = discharged.astimezone(UTC).date() - timedelta(days=1)
            clocks.append(
                FreeTimeClock(
                    FreeTimeKind.COMBINED,
                    number,
                    discharged,
                    last,
                    end_of_day(last),
                    _stop(group, FreeTimeKind.COMBINED),
                    free_days_destination,
                )
            )
        # --- #259 origin detention
        origin = origin_clock(number, group, free_days_origin)
        if origin is not None:
            clocks.append(origin)
    return clocks


def governing_clock(clocks: Sequence[FreeTimeClock]) -> FreeTimeClock | None:
    """The running clock that ends first (ties: demurrage first, then container number)."""
    running = [c for c in clocks if c.running]
    if not running:
        return None
    return min(running, key=lambda c: (c.expires_at, c.kind.value, c.container_number or ""))


def alert_key(shipment_id: uuid.UUID, clock: FreeTimeClock, hours_before: int) -> str:
    # The destination kinds keep their original key shape (no container): a live timer that has
    # already fired must not be planned again under a new key. Origin clocks (#259) are new, so
    # they carry the container number (ADR 0355).
    container = (
        f"{clock.container_number or '-'}:" if clock.kind is FreeTimeKind.ORIGIN_DETENTION else ""
    )
    return (
        f"shipment:{shipment_id}:freetime:{clock.kind.value}:{container}"
        f"{int(clock.expires_at.timestamp())}:{hours_before}h"
    )


def plan_free_time_alerts(
    shipment_id: uuid.UUID,
    clocks: Sequence[FreeTimeClock],
    *,
    now: datetime,
    include_past: bool = False,
) -> list[PlannedFreeTimeAlert]:
    """Timers for the governing clock: 48 h and 24 h before it ends (only those still ahead) and
    one when it ends (even if that has passed: it fires at once, once). `include_past` keeps the
    early warnings that are already due (a firing timer checks it is still current with it)."""
    clock = governing_clock(clocks)
    if clock is None:
        return []
    plan: list[PlannedFreeTimeAlert] = []
    for h in FREE_TIME_ALERT_HOURS:
        due = clock.expires_at - timedelta(hours=h)
        if h > 0 and due <= now and not include_past:
            continue
        plan.append(
            PlannedFreeTimeAlert(
                max(due, now) if h == 0 else due, h, alert_key(shipment_id, clock, h), clock
            )
        )
    return plan


# --- #259 origin detention (ADR 0355)


def _origin_start(events: Sequence[TrackedEvent]) -> datetime | None:
    """The empty container leaving the depot: PICK, or an empty gate-out, at origin."""
    hits = [
        e.event_at
        for e in events
        if e.actual
        and e.role is LocationRole.ORIGIN
        and (
            (e.event_code == EquipmentEventCode.PICK.value and e.empty is not EmptyIndicator.LADEN)
            or (e.event_code == EquipmentEventCode.GTOT.value and e.empty is EmptyIndicator.EMPTY)
        )
    ]
    return min(hits) if hits else None


def _origin_stop(events: Sequence[TrackedEvent]) -> datetime | None:
    """The laden container gated in at the port of loading, or (many feeds never report that
    gate-in) the earliest actual LOAD or DEPA at origin, or the discharge at destination."""
    hits = [
        e.event_at
        for e in events
        if e.actual
        and e.role is LocationRole.ORIGIN
        and (
            (e.event_code == EquipmentEventCode.GTIN.value and e.empty is EmptyIndicator.LADEN)
            or e.event_code in (EquipmentEventCode.LOAD.value, TransportEventCode.DEPA.value)
        )
    ]
    discharged = _discharge(events)
    if discharged is not None:
        hits.append(discharged)
    return min(hits) if hits else None


def origin_clock(
    number: str | None, events: Sequence[TrackedEvent], free_days: int | None
) -> FreeTimeClock | None:
    """Detention at origin: from the empty pick-up (day 1, the stricter convention) to the laden
    gate-in at the port of loading. No clock without a pick-up or without known free days."""
    if free_days is None:
        return None
    started = _origin_start(events)
    if started is None:
        return None
    first = started.astimezone(UTC).date()
    last = first - timedelta(days=1) if free_days == 0 else first + timedelta(days=free_days - 1)
    stopped = _origin_stop(events)
    if stopped is not None and stopped < started:
        stopped = None
    return FreeTimeClock(
        FreeTimeKind.ORIGIN_DETENTION, number, started, last, end_of_day(last), stopped, free_days
    )
