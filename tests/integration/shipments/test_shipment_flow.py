"""End to end through the API (ADR 0071): status tracks derived from recorded facts, manual moves
with their guards, cross-track guards, hold / resume / cancel / close, history and timeline."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    T0,
    TASKS,
    URL,
    add_booking,
    add_line,
    detail,
    make_shipment,
    milestone,
    states,
    task_body,
    transition,
    waive_all,
)


async def _confirm(client: httpx.AsyncClient, ws: Workspace, sid: str, booking_id: str) -> None:
    r = await client.post(
        f"{URL}/{sid}/bookings/{booking_id}/confirm",
        json={"booking_number": "SYN123456"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text


async def test_export_tracks_follow_the_facts(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    ws = other_ws  # DE: no realisation scheme, so regulatory completes once sailed
    s = await make_shipment(client, ws)
    sid = s["id"]
    assert states(s) == {
        "ops": "planning",
        "documents": "not_started",
        "money": "not_invoiced",
        "regulatory": "not_started",
        "status": "open",
        "phase": "planning",
    }
    assert s["stage"] == "planning"  # deprecated alias
    assert s["tracks"]["ops"]["complete"] is False
    assert s["version"] == 1

    # A confirmed booking alone doesn't book: the cargo lines are a requirement.
    booking = await add_booking(client, ws, sid, status="confirmed")
    assert states(await detail(client, ws, sid))["ops"] == "planning"
    await add_line(client, ws, sid)
    d = await detail(client, ws, sid)
    assert (states(d)["ops"], d["phase"], d["stage"]) == ("booked", "pre_shipment", "booking")
    assert booking["status"] == "confirmed"

    # Sailing needs the milestone and the export clearance (cross-track guard).
    r = await transition(client, ws, sid, "ops", "sailed")
    assert r.status_code == 409
    assert r.json()["details"] == {
        "code": "guard_failed",
        "track": "ops",
        "from": "booked",
        "to": "sailed",
        "missing": ["milestone:SAILED", "track:regulatory:cleared"],
    }
    # The sailed milestone alone takes operations only as far as gated in.
    await milestone(client, ws, sid, "SAILED", T0 - timedelta(hours=1))
    assert states(await detail(client, ws, sid))["ops"] == "gated_in"

    # Filing needs the pre-shipment documents (the old docs -> customs guard).
    r = await transition(client, ws, sid, "regulatory", "filed")
    assert r.status_code == 409
    assert "document:CI" in r.json()["details"]["missing"]
    await waive_all(client, ws, sid)
    assert states(await detail(client, ws, sid))["documents"] == "in_progress"
    r = await transition(client, ws, sid, "regulatory", "filed")
    assert r.status_code == 200, r.text
    assert r.json()["stage"] == "customs"

    # Clearance recorded: regulatory clears, operations sails, nothing left after shipment.
    await milestone(client, ws, sid, "CUSTOMS_CLEARED", T0 - timedelta(hours=5))
    d = await detail(client, ws, sid)
    assert states(d) == {
        "ops": "sailed",
        "documents": "in_progress",
        "money": "not_invoiced",
        "regulatory": "complete",
        "status": "open",
        "phase": "in_transit",
    }
    assert d["tracks"]["regulatory"]["complete"] is True

    # Arrival, delivery, the documents presented.
    await milestone(client, ws, sid, "ARRIVED", T0)
    await milestone(client, ws, sid, "DELIVERED", T0)
    await waive_all(client, ws, sid, every=True)
    assert states(await detail(client, ws, sid))["documents"] == "approved"
    await milestone(client, ws, sid, "DOCS_TO_BANK", T0)
    d = await detail(client, ws, sid)
    assert states(d)["ops"] == "delivered"
    assert states(d)["documents"] == "released"
    assert d["phase"] == "post_shipment"
    assert d["stage"] == "payment"

    # Money is the payments module's: no invoice, no manual move.
    r = await transition(client, ws, sid, "money", "paid")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["invoice"]
    r = await transition(client, ws, sid, "shipment", "closed")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["track:money:complete"]


async def test_import_full_path_to_closed(client: httpx.AsyncClient, other_ws: Workspace) -> None:
    ws = other_ws
    s = await make_shipment(
        client, ws, trade_direction="import", origin_country="IN", destination_country="DE"
    )
    sid = s["id"]
    await add_line(client, ws, sid)
    booking = await add_booking(client, ws, sid)
    assert states(await detail(client, ws, sid))["ops"] == "planning"
    await _confirm(client, ws, sid, booking["id"])
    assert states(await detail(client, ws, sid))["ops"] == "booked"

    # An import sails without our clearance; it is cleared on arrival.
    await milestone(client, ws, sid, "SAILED", T0 - timedelta(days=2))
    await milestone(client, ws, sid, "ARRIVED", T0 - timedelta(hours=3))
    assert states(await detail(client, ws, sid))["ops"] == "arrived"
    r = await transition(client, ws, sid, "ops", "delivered")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["track:regulatory:cleared"]

    await waive_all(client, ws, sid, every=True)
    await milestone(client, ws, sid, "IMPORT_CLEARED", T0 - timedelta(hours=2))
    d = await detail(client, ws, sid)
    assert states(d)["regulatory"] == "complete"
    assert states(d)["documents"] == "approved"
    assert (await transition(client, ws, sid, "ops", "delivered")).status_code == 200
    assert (await transition(client, ws, sid, "documents", "released")).status_code == 200
    # Payables aren't recorded yet: a person moves an import's money.
    assert (await transition(client, ws, sid, "money", "invoiced")).status_code == 200
    r = await transition(client, ws, sid, "money", "paid")
    assert r.status_code == 200, r.text
    assert r.json()["phase"] == "ready_to_close"

    r = await transition(client, ws, sid, "shipment", "closed")
    assert r.status_code == 200, r.text
    d = await detail(client, ws, sid)
    assert (d["status"], d["phase"], d["stage"]) == ("closed", "closed", "closed")
    assert d["transitions"] == []
    assert d["risk_level"] == "on_track"
    assert all(t["complete"] for t in d["tracks"].values())

    # A closed shipment can't change.
    r = await client.post(TASKS, json=task_body(sid, title="Too late"), headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "shipment_closed"
    r = await transition(client, ws, sid, "ops", "arrived", reason="x")
    assert r.json()["details"]["code"] == "shipment_closed"


async def test_detail_offers_every_move_with_what_it_needs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    d = await detail(client, ws, s["id"])
    assert d["phase_label"] == "Planning"
    options = {(o["track"], o["to"]): o for o in d["transitions"]}
    booked = options[("ops", "booked")]
    assert booked["allowed"] is False
    assert booked["missing"] == ["cargo_lines", "confirmed_booking"]
    assert booked["missing_labels"] == ["at least one cargo line", "a confirmed booking"]
    assert options[("documents", "in_progress")]["allowed"] is True
    assert options[("regulatory", "not_applicable")]["needs_reason"] is True
    assert options[("shipment", "on_hold")]["needs_reason"] is True
    assert options[("shipment", "closed")]["allowed"] is False
    # India realises export proceeds: money ends at realised.
    assert ("money", "realised") in options


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"to": "at_sea"}, 422),
        ({"track": "ops", "to": "at_sea"}, 422),
        ({"track": "ops", "to": "planning"}, 409),
        ({"track": "documents", "to": "in_progress"}, 200),
    ],
)
async def test_transition_bodies(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, str], status: int
) -> None:
    s = await make_shipment(client, ws)
    r = await client.post(f"{URL}/{s['id']}/transitions", json=body, headers=ws.headers())
    assert r.status_code == status, r.text
    if status == 409:
        assert r.json()["details"]["code"] == "illegal_transition"


async def test_backward_moves_need_a_reason_and_honest_facts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    assert (await transition(client, ws, sid, "documents", "in_progress")).status_code == 200
    r = await transition(client, ws, sid, "documents", "not_started")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["reason"]
    r = await transition(client, ws, sid, "documents", "not_started", reason="Started by mistake")
    assert r.status_code == 200
    # Once a fact proves the later state, going back is refused until it is corrected.
    await add_line(client, ws, sid)
    await add_booking(client, ws, sid, status="confirmed")
    r = await transition(client, ws, sid, "ops", "planning", reason="Rolled")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["facts:ops:booked"]


async def test_hold_resume_and_frozen_tracks(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    r = await transition(client, ws, sid, "shipment", "on_hold")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["reason"]
    r = await transition(client, ws, sid, "shipment", "on_hold", reason="   ")
    assert r.status_code == 422  # blank reason fails validation

    r = await transition(client, ws, sid, "shipment", "on_hold", reason="Buyer asked to wait")
    assert r.status_code == 200
    held = r.json()
    assert (held["status"], held["phase"], held["stage"]) == ("on_hold", "on_hold", "on_hold")
    assert held["hold_reason"] == "Buyer asked to wait"

    r = await transition(client, ws, sid, "documents", "in_progress")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "shipment_on_hold"
    # Facts still move the tracks while on hold.
    await add_line(client, ws, sid)
    await add_booking(client, ws, sid, status="confirmed")
    assert states(await detail(client, ws, sid))["ops"] == "booked"

    r = await transition(client, ws, sid, "shipment", "open")
    assert r.status_code == 200
    resumed = r.json()
    assert (resumed["status"], resumed["phase"]) == ("open", "pre_shipment")
    assert resumed["hold_reason"] is None


async def test_cancel_from_hold_and_nothing_after(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    r = await transition(client, ws, sid, "shipment", "on_hold", reason="Credit check")
    assert r.status_code == 200
    assert (await transition(client, ws, sid, "shipment", "cancelled")).status_code == 409
    r = await transition(client, ws, sid, "shipment", "cancelled", reason="Buyer withdrew")
    assert r.status_code == 200
    assert r.json()["cancel_reason"] == "Buyer withdrew"
    assert r.json()["phase"] == "cancelled"
    r = await transition(client, ws, sid, "shipment", "open")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "shipment_closed"


async def test_transition_with_stale_if_match_is_412(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    hold = ("shipment", "on_hold")
    r = await transition(client, ws, s["id"], *hold, reason="x", headers={"If-Match": 'W/"7"'})
    assert r.status_code == 412
    assert r.json()["details"] == {"current_version": 1}
    r = await transition(client, ws, s["id"], *hold, reason="x", headers={"If-Match": 'W/"1"'})
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"2"'


async def test_history_timeline_events_and_audit(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    await add_line(client, ws, sid)
    await add_booking(client, ws, sid, status="confirmed")  # derived: ops booked
    await transition(client, ws, sid, "documents", "in_progress")  # manual

    r = await client.get(f"{URL}/{sid}/track-changes", headers=ws.headers())
    assert r.status_code == 200, r.text
    history = r.json()["items"]
    assert [(h["track"], h["from_state"], h["to_state"], h["source"]) for h in history] == [
        ("documents", "not_started", "in_progress", "manual"),
        ("ops", "planning", "booked", "derived"),
    ]
    assert history[0]["actor_id"] == str(ws.owner_id)
    assert history[0]["proposal"] == "transition"
    assert history[1]["evidence"] == ["confirmed_booking"]
    assert history[1]["proposal"] == "booking_recorded"
    assert history[1]["to_label"] == "Booked"
    only_ops = await client.get(
        f"{URL}/{sid}/track-changes", params={"track": "ops", "limit": 1}, headers=ws.headers()
    )
    assert [h["track"] for h in only_ops.json()["items"]] == ["ops"]

    timeline = (await client.get(f"{URL}/{sid}/timeline", headers=ws.headers())).json()
    track_items = [i for i in timeline["items"] if i["kind"] == "track"]
    assert [i["label"] for i in track_items] == [
        "Documents: Not started → In progress",
        "Operations: Planning → Booked",
    ]
    events = [i["type"] for i in timeline["items"] if i["kind"] == "event"]
    assert "shipment.track_changed" not in events  # shown as the track item instead
    assert events[:2] == ["shipment.booking_recorded", "shipment.line_added"]
    booking_event = next(i for i in timeline["items"] if i["type"] == "shipment.booking_recorded")
    assert booking_event["payload"]["track_changes"] == [
        {
            "track": "ops",
            "from": "planning",
            "to": "booked",
            "source": "derived",
            "evidence": ["confirmed_booking"],
        }
    ]

    audit = await client.get(
        "/api/v1/audit",
        params={"subject_type": "shipment", "subject_id": sid},
        headers=ws.headers(),
    )
    assert audit.status_code == 200, audit.text
    entries = audit.json()["items"]
    assert any("Status changed" in e["summary"] for e in entries)
    booked = next(e for e in entries if "Booking added" in e["summary"])
    assert booked["changes"]["tracks.ops"] == {"from": "planning", "to": "booked"}


async def test_track_history_is_404_for_unknown_shipments(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(
        f"{URL}/01936f1e-0000-7000-8000-000000000099/track-changes", headers=ws.headers()
    )
    assert r.status_code == 404


async def test_timeline_includes_milestones(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    await milestone(client, ws, s["id"], "CARGO_READY", T0 - timedelta(days=1))
    items = (await client.get(f"{URL}/{s['id']}/timeline", headers=ws.headers())).json()["items"]
    ms = [i for i in items if i["kind"] == "milestone"]
    assert ms == [
        {
            "kind": "milestone",
            "at": ms[0]["at"],
            "type": "CARGO_READY",
            "label": "Cargo ready",
            "actor_type": None,
            "payload": {
                "status": "done",
                "planned_at": None,
                "actual_at": ms[0]["payload"]["actual_at"],
                "location": None,
            },
        }
    ]
