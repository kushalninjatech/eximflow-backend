"""The Logistics desk's open items (pure; ADR 0456 "Logistics desk (#81)").

Every deadline comes from a record: a booking cut-off, the shipment's ETD or a roll-over's new
ETD. Day offsets ("ETD - 10 days", "first cut-off - 3 days") are counted on the calendar of the
port of loading's own time zone, so they keep their local time across a daylight-saving change.
An item with no source for a deadline has none. A passed cut-off keeps its (past) deadline.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.ai.desks.candidates import OpenItem
from app.ai.desks.snapshot import Snapshot
from app.core import copy
from app.core.shipment_constants import OpsState, ShipmentStatus

NO_BOOKING_DAYS = 10
CARGO_READY_LEAD_DAYS = 3
BEFORE_SAILING = frozenset(
    s.value for s in (OpsState.PLANNING, OpsState.BOOKED, OpsState.CARGO_READY, OpsState.GATED_IN)
)
TERMINAL = frozenset({ShipmentStatus.CLOSED.value, ShipmentStatus.CANCELLED.value})
CUTOFF_KINDS = ("si", "vgm", "cy", "doc")


# ---------------------------------------------------------------- time in the port's zone


def port_zone(snapshot: Snapshot) -> ZoneInfo:
    name = snapshot.value("port.pol.time_zone")
    try:
        return ZoneInfo(str(name)) if name else ZoneInfo("UTC")
    except (ValueError, KeyError):
        return ZoneInfo("UTC")


def days_before(at: datetime, days: int, zone: ZoneInfo) -> datetime:
    """`at` minus whole calendar days at the same local time in `zone` (DST-aware), in UTC."""
    local = at.astimezone(zone)
    shifted = datetime.combine(local.date() - timedelta(days=days), local.timetz())
    return shifted.replace(tzinfo=zone).astimezone(UTC)


def port_time(at: datetime, snapshot: Snapshot) -> str:
    """ "Sat 12 Dec 14:00 (Nhava Sheva)": the port's own clock, never the reader's locale. When
    the port's own zone is unknown (country zone or UTC), the title names the zone used."""
    zone = port_zone(snapshot)
    local = at.astimezone(zone)
    day = copy.DESK_LOGISTICS_WEEKDAYS[local.weekday()]
    month = copy.DESK_LOGISTICS_MONTHS[local.month - 1]
    text = f"{day} {local.day:02d} {month} {local.hour:02d}:{local.minute:02d}"
    port = snapshot.value("port.pol.name") or snapshot.value("port.pol.code")
    if port and snapshot.value("port.pol.zone_exact") is True:
        return copy.DESK_LOGISTICS_PORT_CLOCK["exact"].format(time=text, port=port)
    return copy.DESK_LOGISTICS_PORT_CLOCK["approximate"].format(time=text, zone=zone.key)


def port_date(day: date) -> str:
    return f"{day.day:02d} {copy.DESK_LOGISTICS_MONTHS[day.month - 1]} {day.year}"


# ---------------------------------------------------------------- facts


def dt(snapshot: Snapshot, key: str) -> datetime | None:
    value = snapshot.value(key)
    return value if isinstance(value, datetime) else None


def _flag(snapshot: Snapshot, key: str) -> bool:
    return snapshot.value(key) is True


def _ids(snapshot: Snapshot, key: str) -> list[str]:
    value = snapshot.value(key)
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def cutoff(snapshot: Snapshot, kind: str) -> datetime | None:
    return dt(snapshot, f"cutoff.{kind}") if _flag(snapshot, "booking.present") else None


def earliest_cutoff(snapshot: Snapshot) -> datetime | None:
    times = [t for k in CUTOFF_KINDS if (t := cutoff(snapshot, k)) is not None]
    return min(times) if times else None


def before_sailing(snapshot: Snapshot) -> bool:
    return (
        snapshot.value("shipment.status") not in TERMINAL
        and snapshot.value("shipment.ops_state") in BEFORE_SAILING
        and not _flag(snapshot, "milestone.sailed")
    )


def _title(code: str, **values: object) -> str:
    return copy.DESK_LOGISTICS_ITEMS[code].format(**values)[:200]


def _item(
    snapshot: Snapshot,
    key: str,
    title: str,
    *,
    facts: Sequence[str],
    deadline: datetime | None,
    priority: int,
    waiting_on: str | None,
) -> OpenItem:
    return OpenItem(
        key=key,
        title=title,
        deadline=deadline,
        priority=priority,
        facts=tuple(facts),
        provenance=snapshot.least_trusted(facts),
        waiting_on=waiting_on,
    )


# ---------------------------------------------------------------- the plan


def items_for(snapshot: Snapshot, now: datetime) -> list[OpenItem]:
    if snapshot.value("shipment.status") in TERMINAL:
        return []
    items: list[OpenItem] = []
    if before_sailing(snapshot):
        items += _booking_items(snapshot, now)
        items += _cutoff_items(snapshot)
        items += _cargo_items(snapshot)
        items += _rolled_items(snapshot)
    items += _tracking_items(snapshot)
    return items


def _booking_items(snapshot: Snapshot, now: datetime) -> list[OpenItem]:
    out: list[OpenItem] = []
    zone = port_zone(snapshot)
    etd = dt(snapshot, "shipment.etd")
    first = earliest_cutoff(snapshot)
    if confirmation_changes(snapshot):
        out.append(
            _item(
                snapshot,
                "booking_confirmation_to_apply",
                _title("booking_confirmation_to_apply"),
                facts=tuple(
                    k for k in ("bc.etd", "bc.voyage", "bc.vessel_differs") if k in snapshot.facts
                ),
                deadline=first,
                priority=15,
                waiting_on="person",
            )
        )
    if not _flag(snapshot, "booking.present"):
        if etd is not None:
            due = days_before(etd, NO_BOOKING_DAYS, zone)
            if now < due:
                # Before the window: an item due when it opens, so the case wakes then.
                out.append(
                    _item(
                        snapshot,
                        "booking_window",
                        _title("booking_window", at=port_time(due, snapshot)),
                        facts=("booking.present", "shipment.etd"),
                        deadline=due,
                        priority=90,
                        waiting_on="person",
                    )
                )
            else:
                out.append(
                    _item(
                        snapshot,
                        "no_booking_near_etd",
                        _title("no_booking_near_etd", at=port_time(etd, snapshot)),
                        facts=("booking.present", "shipment.etd", "quotes.count", "quote.amount"),
                        deadline=due,
                        priority=10,
                        waiting_on="person",
                    )
                )
        return out
    if not _flag(snapshot, "booking.confirmed"):
        out.append(
            _item(
                snapshot,
                "booking_unconfirmed",
                _title("booking_unconfirmed"),
                facts=("booking.status",),
                deadline=first,
                priority=15,
                waiting_on="forwarder",
            )
        )
    return out


def bc_etd_differs(snapshot: Snapshot) -> bool:
    read = snapshot.value("bc.etd")
    if not isinstance(read, date) or isinstance(read, datetime):
        return False
    etd = dt(snapshot, "shipment.etd")
    return etd is None or etd.astimezone(port_zone(snapshot)).date() != read


def bc_voyage_differs(snapshot: Snapshot) -> bool:
    read = snapshot.value("bc.voyage")
    if not isinstance(read, str) or not read or not _flag(snapshot, "booking.present"):
        return False
    current = snapshot.value("booking.voyage_no")
    return "".join(str(current or "").upper().split()) != read


def confirmation_changes(snapshot: Snapshot) -> tuple[str, ...]:
    """Which shipment facts the read booking confirmation disagrees with."""
    found = []
    if bc_etd_differs(snapshot):
        found.append("etd")
    if bc_voyage_differs(snapshot):
        found.append("voyage")
    if _flag(snapshot, "bc.vessel_differs"):
        found.append("vessel")
    return tuple(found)


def _cutoff_items(snapshot: Snapshot) -> list[OpenItem]:
    out: list[OpenItem] = []
    si = cutoff(snapshot, "si")
    if si is not None and not (
        _flag(snapshot, "si.sent") or _flag(snapshot, "milestone.si_submitted")
    ):
        out.append(
            _item(
                snapshot,
                "si_cutoff",
                _title("si_cutoff", at=port_time(si, snapshot)),
                facts=("cutoff.si", "si.sent", "milestone.si_submitted"),
                deadline=si,
                priority=10,
                waiting_on="person",
            )
        )
    vgm = cutoff(snapshot, "vgm")
    if vgm is not None and not (
        _flag(snapshot, "vgm.declared") or _flag(snapshot, "milestone.vgm_submitted")
    ):
        out.append(
            _item(
                snapshot,
                "vgm_cutoff",
                _title("vgm_cutoff", at=port_time(vgm, snapshot)),
                facts=("cutoff.vgm", "vgm.declared"),
                deadline=vgm,
                priority=10,
                waiting_on="person",
            )
        )
    docs = cutoff(snapshot, "doc")
    open_docs = snapshot.value("docs.open_required")
    if (
        docs is not None
        and isinstance(open_docs, int)
        and open_docs > 0
        and not _flag(snapshot, "milestone.docs_submitted")
    ):
        out.append(
            _item(
                snapshot,
                "docs_cutoff",
                _title("docs_cutoff", at=port_time(docs, snapshot), count=open_docs),
                facts=("cutoff.doc", "docs.open_required"),
                deadline=docs,
                priority=20,
                waiting_on="person",
            )
        )
    gate = cutoff(snapshot, "cy")
    if gate is not None and not _flag(snapshot, "milestone.gate_in"):
        out.append(
            _item(
                snapshot,
                "gate_in_cutoff",
                _title("gate_in_cutoff", at=port_time(gate, snapshot)),
                facts=("cutoff.cy", "milestone.gate_in"),
                deadline=gate,
                priority=20,
                waiting_on="supplier",
            )
        )
    return out


def cargo_cutoff(snapshot: Snapshot) -> datetime | None:
    """The cut-off the cargo must be ready for: gate-in, else SI."""
    return cutoff(snapshot, "cy") or cutoff(snapshot, "si")


def _cargo_items(snapshot: Snapshot) -> list[OpenItem]:
    if _flag(snapshot, "milestone.cargo_ready"):
        return []
    ready = snapshot.value("cargo.ready_date")
    if not isinstance(ready, date):
        first = earliest_cutoff(snapshot)
        due = days_before(first, CARGO_READY_LEAD_DAYS, port_zone(snapshot)) if first else None
        return [
            _item(
                snapshot,
                "cargo_ready_unknown",
                _title("cargo_ready_unknown"),
                facts=("cargo.ready_date", "milestone.cargo_ready"),
                deadline=due,
                priority=30,
                waiting_on="supplier",
            )
        ]
    limit = cargo_cutoff(snapshot)
    if limit is None or ready <= limit.astimezone(port_zone(snapshot)).date():
        return []
    return [
        _item(
            snapshot,
            "cargo_ready_late",
            _title("cargo_ready_late", ready=port_date(ready), at=port_time(limit, snapshot)),
            facts=("cargo.ready_date", "cutoff.cy", "cutoff.si"),
            deadline=limit,
            priority=20,
            waiting_on="person",
        )
    ]


def _rolled_items(snapshot: Snapshot) -> list[OpenItem]:
    out: list[OpenItem] = []
    for ref in _ids(snapshot, "rollovers"):
        key = f"rollover.{ref}.to_etd"
        new_etd = dt(snapshot, key)
        at = port_time(new_etd, snapshot) if new_etd else "?"
        out.append(
            _item(
                snapshot,
                f"container_rolled:{ref}",
                _title("container_rolled", at=at),
                facts=(key,),
                deadline=new_etd,
                priority=10,
                waiting_on="forwarder",
            )
        )
    return out


def _tracking_items(snapshot: Snapshot) -> list[OpenItem]:
    out: list[OpenItem] = []
    for ref in _ids(snapshot, "tracking.alerts_open"):
        out.append(
            _item(
                snapshot,
                f"tracking_alert_open:{ref}",
                _title("tracking_alert_open"),
                facts=("tracking.alerts_open",),
                deadline=None,
                priority=20,
                waiting_on="person",
            )
        )
    for ref in _ids(snapshot, "exceptions.open"):
        kind = str(snapshot.value(f"exception.{ref}.kind") or "")
        out.append(
            _item(
                snapshot,
                f"exception_open:{ref}",
                _title("exception_open", kind=copy.DESK_LOGISTICS_EXCEPTION_KINDS.get(kind, kind)),
                facts=(f"exception.{ref}.kind",),
                # An open exception has no chosen plan yet, so no plan due date to follow.
                deadline=None,
                priority=10,
                waiting_on="person",
            )
        )
    return out
