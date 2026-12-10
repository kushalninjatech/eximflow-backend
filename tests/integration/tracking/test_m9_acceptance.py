"""M9 acceptance: simulated event streams produce the right milestones, status-track moves (through
the coordinator's guards), ETA updates, alerts, buyer-update drafts and free-time timers, with a
frozen clock."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.shipment_constants import MilestoneCode
from app.core.tracking_constants import EmptyIndicator, EventClassifier, LocationRole
from app.schemas.shipment import MilestoneRecord
from app.services.shipments.proposals import MilestoneRecorded
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.tracking.free_time import end_of_day
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import apply, system_ctx
from tests.integration.tracking.support import (
    activate,
    event,
    ingest,
    registry,
    rows,
    seed_shipment,
    subscribe,
    waive_required_documents,
)

T = datetime(2031, 3, 3, 8, 0, tzinfo=UTC)
D, X = LocationRole.DESTINATION, LocationRole.TRANSSHIPMENT
EST = EventClassifier.EST


@pytest.fixture(autouse=True)
async def _desks_off(ws: Workspace) -> None:
    """The desks are on by default (ADR 0456) and add their own wake timers; these tests count
    the timers that fire, so they run with the documentation and logistics desks off."""
    for feature in (AIFeature.DOCUMENTATION_DESK, AIFeature.LOGISTICS_DESK):
        await turn_off(ws.sessions, ws.tenant_id, feature)


async def _shipment(ws: Workspace, sid: object) -> dict[str, object]:
    (row,) = await rows(
        ws,
        "SELECT ops_state, regulatory_state, phase, etd, eta, baseline_eta, tracking_delay_hours,"
        " risk_level, risk_reasons"
        " FROM shipments WHERE id = :id",
        id=sid,
    )
    return dict(row._mapping)


async def _milestones(ws: Workspace, sid: object) -> dict[str, tuple[object, object, str]]:
    found = await rows(
        ws,
        "SELECT code, actual_at, planned_at, source FROM milestones WHERE shipment_id = :id",
        id=sid,
    )
    return {r[0]: (r[1], r[2], r[3]) for r in found}


async def _tasks(ws: Workspace, sid: object) -> list[str]:
    found = await rows(
        ws,
        "SELECT title FROM tasks WHERE shipment_id = :id AND source = 'tracking' ORDER BY created_at",
        id=sid,
    )
    return [r[0] for r in found]


async def _drafts(ws: Workspace, sid: object) -> list[tuple[str, str, str]]:
    found = await rows(
        ws,
        "SELECT action_type, status, payload->>'subject' FROM approvals"
        " WHERE subject_id = :id ORDER BY created_at",
        id=sid,
    )
    return [(r[0], r[1], r[2]) for r in found]


async def test_full_voyage_event_stream(ws: Workspace) -> None:
    s = await seed_shipment(ws, at=T)
    reg = registry()
    sub = await subscribe(ws, s.id, reg, at=T)
    await activate(ws, sub.id)

    # Day 4: gate-in and loading on the booked vessel -> milestones only, no alerts.
    r = await ingest(
        ws,
        sub.id,
        [event("GTIN", T + timedelta(days=4)), event("LOAD", T + timedelta(days=4, hours=20))],
        at=T + timedelta(days=4, hours=21),
    )
    assert r.new_events == 2
    assert r.alerts == []
    m = await _milestones(ws, s.id)
    assert m["GATE_IN"][0] == T + timedelta(days=4)
    assert m["GATE_IN"][2] == "carrier_api"
    assert m["LOADED"][0] == T + timedelta(days=4, hours=20)

    # Day 5: departure -> SAILED, operations sail (the clearance guard holds), regulatory waits
    # for post-shipment obligations (India realises export proceeds), buyer update drafted.
    sailed_at = T + timedelta(days=5, hours=2)
    r = await ingest(ws, sub.id, [event("DEPA", sailed_at)], at=sailed_at + timedelta(hours=1))
    assert r.transitions == ["ops:sailed", "regulatory:post_shipment"]
    assert r.alerts == ["departed"]
    assert r.drafts == 1
    state = await _shipment(ws, s.id)
    assert (state["ops_state"], state["phase"]) == ("sailed", "in_transit")
    assert state["regulatory_state"] == "post_shipment"
    assert state["etd"] == sailed_at
    drafts = await _drafts(ws, s.id)
    assert drafts == [("send_buyer_update", "pending", f"Shipment {s.ref}: sailed")]

    # Day 10: carrier now expects arrival 3 days later -> ETA updated, delay measured from the
    # first ETA, risk on watch, task + buyer draft.
    new_eta = T + timedelta(days=29)
    r = await ingest(
        ws, sub.id, [event("ARRI", new_eta, role=D, cls=EST)], at=T + timedelta(days=10)
    )
    assert r.alerts == ["eta_slip"]
    state = await _shipment(ws, s.id)
    assert state["eta"] == new_eta
    assert state["baseline_eta"] == T + timedelta(days=26)
    assert state["tracking_delay_hours"] == 72
    assert state["risk_level"] == "watch"
    assert [x["code"] for x in state["risk_reasons"]] == ["eta_delayed"]  # type: ignore[union-attr]
    assert any("arrival moved 72 h later" in t for t in await _tasks(ws, s.id))
    assert len(await _drafts(ws, s.id)) == 2
    m = await _milestones(ws, s.id)
    assert m["ARRIVED"][1] == new_eta
    assert m["ARRIVED"][0] is None

    # Transshipment on the way (no dwell alert: it moved on in time).
    await ingest(
        ws,
        sub.id,
        [
            event("DISC", T + timedelta(days=14), role=X),
            event("LOAD", T + timedelta(days=16), role=X),
        ],
        at=T + timedelta(days=16, hours=1),
    )
    assert "TRANSHIPMENT" in await _milestones(ws, s.id)

    # Day 29: arrival and discharge -> ARRIVED, operations arrive, free-time timers planned.
    arrived = T + timedelta(days=29, hours=3)
    discharged = arrived + timedelta(hours=10)
    r = await ingest(
        ws,
        sub.id,
        [event("ARRI", arrived, role=D), event("DISC", discharged, role=D)],
        at=discharged + timedelta(hours=1),
    )
    assert r.transitions == ["ops:arrived"]
    assert "arrived" in r.alerts
    state = await _shipment(ws, s.id)
    assert (state["ops_state"], state["phase"]) == ("arrived", "post_shipment")
    m = await _milestones(ws, s.id)
    assert m["ARRIVED"][0] == arrived
    assert m["DISCHARGED"][0] == discharged
    expires = end_of_day(date(2031, 4, 5))  # 5 free days, discharge day counts as day 1
    timers = await rows(
        ws,
        "SELECT due_at, status FROM timers WHERE subject_id = :id AND kind = 'tracking.free_time'"
        " ORDER BY due_at",
        id=s.id,
    )
    assert [(t[0], t[1]) for t in timers] == [
        (expires - timedelta(hours=48), "pending"),
        (expires - timedelta(hours=24), "pending"),
        (expires, "pending"),
    ]

    # Replaying the whole stream changes nothing.
    r = await ingest(
        ws,
        sub.id,
        [
            event("ARRI", arrived, role=D),
            event("DISC", discharged, role=D),
            event("DEPA", sailed_at),
        ],
        at=discharged + timedelta(hours=2),
    )
    assert (r.new_events, r.alerts, r.drafts) == (0, [], 0)
    assert len(await _drafts(ws, s.id)) == 3

    # Free-time alerts fire with the frozen clock: 48 h, then expiry.
    ctx = system_ctx(ws)
    at48 = expires - timedelta(hours=48)
    with clock.frozen_at(at48):
        report = await TimerDispatchService(ws.sessions).fire_due(ctx, now=at48)
    assert report.fired == 1
    at24 = expires - timedelta(hours=24)
    with clock.frozen_at(at24):
        report = await TimerDispatchService(ws.sessions).fire_due(ctx, now=at24)
    assert report.fired == 1
    with clock.frozen_at(expires):
        report = await TimerDispatchService(ws.sessions).fire_due(ctx, now=expires)
    assert report.fired == 1
    titles = await _tasks(ws, s.id)
    assert any("free time at destination ends in 48 h" in t for t in titles)
    assert any("free time at destination ends in 24 h" in t for t in titles)
    assert any("free time at destination has ended" in t for t in titles)


async def test_empty_return_stops_free_time(ws: Workspace) -> None:
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    discharged = T + timedelta(days=26)
    await ingest(ws, sub.id, [event("DISC", discharged, role=D)], at=discharged)
    pending = "SELECT count(*) FROM timers WHERE subject_id = :id AND status = 'pending'"
    assert (await rows(ws, pending, id=s.id))[0][0] == 3
    await ingest(
        ws,
        sub.id,
        [event("GTIN", discharged + timedelta(days=2), role=D, empty=EmptyIndicator.EMPTY)],
        at=discharged + timedelta(days=2),
    )
    assert (await rows(ws, pending, id=s.id))[0][0] == 0


async def test_sailing_without_export_clearance_stops_operations_at_gated_in(
    ws: Workspace,
) -> None:
    s = await seed_shipment(ws, at=T, cleared=False)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    r = await ingest(ws, sub.id, [event("DEPA", T + timedelta(days=5))], at=T + timedelta(days=5))
    # The departure proves the cargo was at the port; Sailed waits for the clearance.
    assert r.transitions == ["ops:gated_in"]
    assert "sailed_before_clearance" in r.alerts
    state = await _shipment(ws, s.id)
    assert (state["ops_state"], state["regulatory_state"]) == ("gated_in", "filed")
    assert any("export clearance isn't recorded" in t for t in await _tasks(ws, s.id))
    # The same stream again raises nothing new.
    r = await ingest(
        ws,
        sub.id,
        [event("ARRI", T + timedelta(days=26), role=D, cls=EST)],
        at=T + timedelta(days=6),
    )
    assert "sailed_before_clearance" not in r.alerts


async def test_recording_the_clearance_later_sails_the_shipment(ws: Workspace) -> None:
    """Facts that arrive later unlock the cross-track guard: no tracking event needed."""
    s = await seed_shipment(ws, at=T, filed=False, cleared=False)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    r = await ingest(ws, sub.id, [event("DEPA", T + timedelta(days=5))], at=T + timedelta(days=5))
    assert "sailed_before_clearance" in r.alerts
    assert (await _shipment(ws, s.id))["regulatory_state"] == "not_started"
    await waive_required_documents(ws, s.id)
    with clock.frozen_at(T + timedelta(days=5, hours=2)):
        await apply(
            ws,
            s.id,
            MilestoneRecorded(
                milestone=MilestoneRecord(
                    code=MilestoneCode.CUSTOMS_CLEARED, actual_at=T + timedelta(days=4)
                )
            ),
        )
    state = await _shipment(ws, s.id)
    assert (state["ops_state"], state["regulatory_state"]) == ("sailed", "post_shipment")


async def test_rolled_container_opens_an_exception_plan(ws: Workspace) -> None:
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    next_sailing = T + timedelta(days=12)
    r = await ingest(
        ws,
        sub.id,
        [event("LOAD", next_sailing, cls=EST, vessel="SYNTHETIC DAWN", voyage="101E")],
        at=T + timedelta(days=4),
    )
    assert "rolled" in r.alerts
    assert any("moved to another vessel (SYNTHETIC DAWN)" in t for t in await _tasks(ws, s.id))
    (exc,) = await rows(
        ws,
        "SELECT kind, status, options, facts FROM shipment_exceptions WHERE shipment_id = :id",
        id=s.id,
    )
    assert (exc[0], exc[1]) == ("rolled_container", "open")
    assert [o["key"] for o in exc[2]] == ["priority_loading", "next_sailing"]
    assert exc[2][1]["delay_days"] == 7
    assert exc[3]["alert"]["new_vessel"] == "SYNTHETIC DAWN"
    drafts = await _drafts(ws, s.id)
    assert drafts[-1][2] == f"Shipment {s.ref}: change of vessel"
    # The booking now names the new vessel.
    (b,) = await rows(
        ws, "SELECT vessel_name, voyage_no FROM bookings WHERE shipment_id = :id", id=s.id
    )
    assert tuple(b) == ("SYNTHETIC DAWN", "101E")
    # Seen again: no second plan, task or draft.
    r = await ingest(
        ws,
        sub.id,
        [event("DEPA", next_sailing, cls=EST, vessel="SYNTHETIC DAWN", voyage="101E")],
        at=T + timedelta(days=5),
    )
    assert "rolled" not in r.alerts
    assert (
        len(await rows(ws, "SELECT id FROM shipment_exceptions WHERE shipment_id = :id", id=s.id))
        == 1
    )


async def test_no_buyer_contact_means_no_draft_but_the_task_stays(ws: Workspace) -> None:
    s = await seed_shipment(ws, at=T, buyer_email=None)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    r = await ingest(
        ws,
        sub.id,
        [event("ARRI", T + timedelta(days=30), role=D, cls=EST)],
        at=T + timedelta(days=1),
    )
    assert r.alerts == ["eta_slip"]
    assert r.drafts == 0
    assert await _drafts(ws, s.id) == []
    assert len(await _tasks(ws, s.id)) == 1


async def test_transshipment_dwell_alert(ws: Workspace) -> None:
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    await ingest(ws, sub.id, [event("DEPA", T + timedelta(days=5))], at=T + timedelta(days=5))
    hub = T + timedelta(days=12)
    r = await ingest(ws, sub.id, [event("DISC", hub, role=X)], at=hub)
    assert "transshipment_delay" not in r.alerts
    # A later event arrives (an estimate) 6 days after the discharge: the dwell is detected.
    r = await ingest(
        ws,
        sub.id,
        [event("ARRI", T + timedelta(days=27), role=D, cls=EST)],
        at=hub + timedelta(days=6),
    )
    assert "transshipment_delay" in r.alerts
    assert any("waiting at AEJEA for 6 days" in t for t in await _tasks(ws, s.id))


async def test_live_tracking_off_stores_events_but_applies_nothing(ws: Workspace) -> None:
    """ADR 0080: with Live tracking off the carrier's events are stored and shown, but no
    milestone, track move, ETA, alert, task, buyer update or free-time timer comes from them."""
    s = await seed_shipment(ws, at=T)
    sub = await subscribe(ws, s.id, registry(), at=T)
    await activate(ws, sub.id)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.LIVE_TRACKING)
    before = await _shipment(ws, s.id)
    pending = "SELECT count(*) FROM timers WHERE subject_id = :id AND status = 'pending'"
    timers_before = (await rows(ws, pending, id=s.id))[0][0]

    sailed_at = T + timedelta(days=5, hours=2)
    r = await ingest(
        ws,
        sub.id,
        [
            event("DEPA", sailed_at),
            event("ARRI", T + timedelta(days=29), role=D, cls=EST),
            event("DISC", T + timedelta(days=29), role=D),
        ],
        at=T + timedelta(days=29, hours=1),
    )
    assert r.new_events == 3
    assert (r.milestones, r.transitions, r.alerts, r.drafts) == (0, [], [], 0)
    stored = await rows(ws, "SELECT count(*) FROM tracking_events WHERE shipment_id = :id", id=s.id)
    assert stored[0][0] == 3
    assert await _shipment(ws, s.id) == before
    assert "SAILED" not in await _milestones(ws, s.id)
    assert await _tasks(ws, s.id) == []
    assert await _drafts(ws, s.id) == []
    assert (await rows(ws, pending, id=s.id))[0][0] == timers_before  # no free-time timers
