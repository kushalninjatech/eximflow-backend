"""Logistics desk open items (#81, AC1): pure, from synthetic snapshots; deadlines in the port's zone."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.ai.desks.candidates import OpenItem
from app.ai.desks.logistics.desk import LogisticsDesk
from app.ai.desks.logistics.items import days_before
from app.ai.desks.snapshot import Fact, RecordVersion, Snapshot, fact
from app.core.desk_constants import DeskKey, Provenance

NOW = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
SHIPMENT_ID = uuid.UUID("01900000-0000-7000-8000-000000000001")
FORWARDER = uuid.UUID("01900000-0000-7000-8000-0000000000f1")
FORWARDER_CONTACT = uuid.UUID("01900000-0000-7000-8000-0000000000c1")
BUYER = uuid.UUID("01900000-0000-7000-8000-0000000000b1")
BUYER_CONTACT = uuid.UUID("01900000-0000-7000-8000-0000000000c2")
SUPPLIER = uuid.UUID("01900000-0000-7000-8000-0000000000a1")
SUPPLIER_CONTACT = uuid.UUID("01900000-0000-7000-8000-0000000000c3")
BOOKING = uuid.UUID("01900000-0000-7000-8000-0000000000d1")
SI_DOC = uuid.UUID("01900000-0000-7000-8000-0000000000e1")
BC_DOC = uuid.UUID("01900000-0000-7000-8000-0000000000e2")
QUOTE = uuid.UUID("01900000-0000-7000-8000-0000000000e3")

# Provenance of each fact that isn't the default (person-typed records).
_PROVENANCE = {
    "bc.etd": Provenance.AI_UNTRUSTED_INPUT,
    "bc.voyage": Provenance.AI_UNTRUSTED_INPUT,
    "bc.vessel_differs": Provenance.AI_UNTRUSTED_INPUT,
}


def parties() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for role, party, contact, name in (
        ("forwarder", FORWARDER, FORWARDER_CONTACT, "BlueWave Logistics"),
        ("buyer", BUYER, BUYER_CONTACT, "Harbor Foods GmbH"),
        ("supplier", SUPPLIER, SUPPLIER_CONTACT, "Sunrise Mills"),
    ):
        out[f"{role}.party_id"] = str(party)
        out[f"{role}.contact_id"] = str(contact)
        out[f"{role}.channel"] = "email"
        out[f"{role}.name"] = name
    # The supplier of the shipment's purchase orders, also as one of its distinct suppliers.
    out["suppliers"] = [SUPPLIER.hex]
    for key in ("party_id", "contact_id", "channel", "name"):
        out[f"supplier.{SUPPLIER.hex}.{key}"] = out[f"supplier.{key}"]
    return out


def base(**overrides: Any) -> dict[str, Any]:
    """An export shipment at Nhava Sheva (+05:30) with a confirmed booking and nothing open."""
    facts: dict[str, Any] = {
        "shipment.status": "open",
        "shipment.ops_state": "booked",
        "shipment.ref": "EXP-0001",
        "shipment.etd": datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
        "shipment.trade_direction": "export",
        "port.pol.code": "INNSA",
        "port.pol.name": "Nhava Sheva",
        "port.pol.time_zone": "Asia/Kolkata",
        "port.pol.zone_exact": True,
        "booking.present": True,
        "booking.id": str(BOOKING),
        "booking.status": "confirmed",
        "booking.confirmed": True,
        "booking.voyage_no": "123W",
        "cutoff.si": None,
        "cutoff.vgm": None,
        "cutoff.cy": None,
        "cutoff.doc": None,
        "milestone.si_submitted": False,
        "milestone.vgm_submitted": False,
        "milestone.gate_in": False,
        "milestone.docs_submitted": False,
        "milestone.cargo_ready": True,
        "milestone.sailed": False,
        "si.sent": False,
        "si.document_id": str(SI_DOC),
        "vgm.declared": False,
        "docs.open_required": 0,
        "cargo.ready_date": None,
        "cargo.ready_source": None,
        "quotes.count": 0,
        "tracking.alerts_open": [],
        "exceptions.open": [],
        "rollovers": [],
        **parties(),
    }
    facts.update(overrides)
    return facts


def snapshot(facts: dict[str, Any], *, version: int = 3) -> Snapshot:
    typed: dict[str, Fact] = {
        k: fact(v, _PROVENANCE.get(k, Provenance.PERSON)) for k, v in facts.items()
    }
    return Snapshot(
        desk=DeskKey.LOGISTICS,
        subject_type="shipment",
        subject_id=SHIPMENT_ID,
        taken_at=NOW,
        facts=typed,
        versions=(RecordVersion(subject_type="shipment", subject_id=SHIPMENT_ID, version=version),),
    )


# ---------------------------------------------------------------- AC1


SI_AT = datetime(2026, 12, 12, 8, 30, tzinfo=UTC)  # Sat 12 Dec 14:00 at Nhava Sheva (+05:30)
VGM_AT = datetime(2026, 12, 12, 4, 30, tzinfo=UTC)
CY_AT = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
DOC_AT = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
REF = "0190000000007000800000000000abcd"

CASES: dict[str, tuple[dict[str, Any], str, datetime | None]] = {
    "no_booking_near_etd": (
        {"booking.present": False, "shipment.etd": NOW + timedelta(days=10)},
        "no_booking_near_etd",
        NOW,
    ),
    "booking_unconfirmed": (
        {
            "booking.confirmed": False,
            "booking.status": "requested",
            "cutoff.si": SI_AT,
            "cutoff.vgm": VGM_AT,
        },
        "booking_unconfirmed",
        VGM_AT,
    ),
    "booking_confirmation_to_apply": (
        {"bc.document_id": str(BC_DOC), "bc.etd": date(2026, 12, 22), "cutoff.si": SI_AT},
        "booking_confirmation_to_apply",
        SI_AT,
    ),
    "si_cutoff": ({"cutoff.si": SI_AT}, "si_cutoff", SI_AT),
    "vgm_cutoff": ({"cutoff.vgm": VGM_AT}, "vgm_cutoff", VGM_AT),
    "docs_cutoff": ({"cutoff.doc": DOC_AT, "docs.open_required": 2}, "docs_cutoff", DOC_AT),
    "gate_in_cutoff": ({"cutoff.cy": CY_AT}, "gate_in_cutoff", CY_AT),
    "cargo_ready_unknown": (
        {"milestone.cargo_ready": False, "cutoff.si": SI_AT},
        "cargo_ready_unknown",
        datetime(2026, 12, 9, 8, 30, tzinfo=UTC),
    ),
    "cargo_ready_late": (
        {
            "milestone.cargo_ready": False,
            "cargo.ready_date": date(2026, 12, 14),
            "cutoff.cy": CY_AT,
        },
        "cargo_ready_late",
        CY_AT,
    ),
    "tracking_alert_open": ({"tracking.alerts_open": [REF]}, f"tracking_alert_open:{REF}", None),
    "exception_open": (
        {"exceptions.open": [REF], f"exception.{REF}.kind": "rolled_container"},
        f"exception_open:{REF}",
        None,
    ),
    "container_rolled": (
        {"rollovers": [REF], f"rollover.{REF}.to_etd": datetime(2026, 12, 27, 6, 0, tzinfo=UTC)},
        f"container_rolled:{REF}",
        datetime(2026, 12, 27, 6, 0, tzinfo=UTC),
    ),
}


def items(facts: dict[str, Any], now: datetime = NOW) -> dict[str, OpenItem]:
    return {i.key: i for i in LogisticsDesk().open_items(snapshot(facts), now=now)}


@pytest.mark.parametrize("code", sorted(CASES))
def test_ac1_items(code: str) -> None:
    overrides, key, deadline = CASES[code]
    found = items(base(**overrides))
    assert key in found, sorted(found)
    item = found[key]
    assert item.deadline == deadline
    assert item.title
    assert item.title == item.title.strip()
    # Nothing else is open on the base shipment: each item comes from its own facts.
    assert set(items(base())) == set()


def test_si_title_shows_the_port_clock() -> None:
    item = items(base(**{"cutoff.si": SI_AT}))["si_cutoff"]
    assert item.title == "SI cut-off Sat 12 Dec 14:00 (Nhava Sheva); SI not sent"
    assert item.deadline is not None
    assert item.deadline.isoformat() == "2026-12-12T08:30:00+00:00"


def test_no_booking_raised_at_ten_days_not_eleven() -> None:
    eleven = base(**{"booking.present": False, "shipment.etd": NOW + timedelta(days=11)})
    assert "no_booking_near_etd" not in items(eleven)
    ten = base(**{"booking.present": False, "shipment.etd": NOW + timedelta(days=10)})
    assert "no_booking_near_etd" in items(ten)


def test_day_offsets_keep_local_time_across_dst() -> None:
    """Rotterdam moves to summer time on 29 Mar 2026: ETD 3 Apr 10:00 CEST (08:00 UTC) minus 10
    days is 24 Mar 10:00 CET, i.e. 09:00 UTC (a naive 240 h would give 08:00 UTC)."""
    rotterdam = {
        "port.pol.code": "NLRTM",
        "port.pol.name": "Rotterdam",
        "port.pol.time_zone": "Europe/Amsterdam",
    }
    etd = datetime(2026, 4, 3, 8, 0, tzinfo=UTC)
    due = datetime(2026, 3, 24, 9, 0, tzinfo=UTC)
    facts = base(**rotterdam, **{"booking.present": False, "shipment.etd": etd})
    assert "no_booking_near_etd" not in items(facts, now=due - timedelta(minutes=1))
    assert items(facts, now=due)["no_booking_near_etd"].deadline == due
    si = datetime(2026, 3, 30, 8, 0, tzinfo=UTC)  # 10:00 CEST
    late = base(**rotterdam, **{"milestone.cargo_ready": False, "cutoff.si": si})
    found = items(late, now=datetime(2026, 3, 20, tzinfo=UTC))["cargo_ready_unknown"]
    assert found.deadline == datetime(2026, 3, 27, 9, 0, tzinfo=UTC)  # 10:00 CET
    assert days_before(si, 3, ZoneInfo("Europe/Amsterdam")) == found.deadline


def test_done_items_are_not_raised() -> None:
    facts = base(
        **{
            "cutoff.si": SI_AT,
            "cutoff.vgm": VGM_AT,
            "cutoff.cy": CY_AT,
            "cutoff.doc": DOC_AT,
            "si.sent": True,
            "vgm.declared": True,
            "milestone.gate_in": True,
            "docs.open_required": 0,
        }
    )
    assert items(facts) == {}
    on_time = base(
        **{
            "milestone.cargo_ready": False,
            "cargo.ready_date": date(2026, 12, 13),
            "cutoff.cy": CY_AT,
        }
    )
    assert "cargo_ready_late" not in items(on_time)


def test_a_passed_cutoff_keeps_its_deadline() -> None:
    item = items(base(**{"cutoff.si": SI_AT}), now=SI_AT + timedelta(hours=2))["si_cutoff"]
    assert item.deadline == SI_AT


def test_terminal_and_sailed_shipments() -> None:
    busy = {"cutoff.si": SI_AT, "tracking.alerts_open": [REF]}
    assert items(base(**busy, **{"shipment.status": "cancelled"})) == {}
    sailed = items(base(**busy, **{"shipment.ops_state": "sailed"}))
    assert list(sailed) == [f"tracking_alert_open:{REF}"]
    desk = LogisticsDesk()
    assert desk.done(snapshot(base(**{"shipment.status": "closed"})))
    assert desk.done(snapshot(base(**{"shipment.ops_state": "sailed"})))
    assert not desk.done(
        snapshot(base(**{"shipment.ops_state": "sailed", "exceptions.open": [REF]}))
    )
    assert not desk.done(snapshot(base()))


def test_untrusted_reading_marks_the_item() -> None:
    facts = base(**{"bc.document_id": str(BC_DOC), "bc.etd": date(2026, 12, 22)})
    item = items(facts)["booking_confirmation_to_apply"]
    assert item.provenance is Provenance.AI_UNTRUSTED_INPUT
    same = base(**{"bc.document_id": str(BC_DOC), "bc.etd": date(2026, 12, 20)})
    assert "booking_confirmation_to_apply" not in items(same)


def test_a_port_without_its_own_zone_says_so() -> None:
    facts = base(**{"cutoff.si": SI_AT, "port.pol.zone_exact": False})
    item = items(facts)["si_cutoff"]
    assert item.title == (
        "SI cut-off Sat 12 Dec 14:00 (Asia/Kolkata time; the port's own zone is unknown); "
        "SI not sent"
    )
    assert item.deadline == SI_AT


def test_before_the_booking_window_an_item_is_due_when_it_opens() -> None:
    etd = NOW + timedelta(days=11)
    found = items(base(**{"booking.present": False, "shipment.etd": etd}))
    assert list(found) == ["booking_window"]
    assert found["booking_window"].deadline == NOW + timedelta(days=1)
