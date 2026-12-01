"""End to end: create → cargo → book → confirm → every stage to closed, with guards, illegal
transitions, hold/resume and cancel, all through the API."""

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
    make_shipment,
    milestone,
    task_body,
    transition,
    waive_all,
)


async def test_full_path_from_planning_to_closed(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    assert s["stage"] == "planning"
    assert s["ref"].startswith("EXP-")
    assert s["version"] == 1

    await add_line(client, ws, sid)
    r = await transition(client, ws, sid, "booking")
    assert r.status_code == 200, r.text
    assert r.json()["stage"] == "booking"

    booking = await add_booking(client, ws, sid)
    assert booking["status"] == "requested"
    assert booking["is_current"] is True

    # booking -> docs needs a confirmed booking
    r = await transition(client, ws, sid, "docs")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "guard_failed"
    assert r.json()["details"]["missing"] == ["confirmed_booking"]

    r = await client.post(
        f"{URL}/{sid}/bookings/{booking['id']}/confirm",
        json={"booking_number": "SYN123456"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    assert r.json()["confirmed_at"] is not None

    r = await transition(client, ws, sid, "docs")
    assert r.status_code == 200, r.text
    # docs -> customs needs every mandatory document approved or waived (ADR 0041)
    r = await transition(client, ws, sid, "customs")
    assert r.status_code == 409
    missing = r.json()["details"]["missing"]
    assert "document:CI" in missing
    assert "document:PL" in missing
    await waive_all(client, ws, sid)
    r = await transition(client, ws, sid, "customs")
    assert r.status_code == 200, r.text

    # customs -> at_sea needs CUSTOMS_CLEARED and SAILED
    r = await transition(client, ws, sid, "at_sea")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == [
        "milestone:CUSTOMS_CLEARED",
        "milestone:SAILED",
    ]
    await milestone(client, ws, sid, "CUSTOMS_CLEARED", T0 - timedelta(hours=5))
    r = await transition(client, ws, sid, "at_sea")
    assert r.json()["details"]["missing"] == ["milestone:SAILED"]
    await milestone(client, ws, sid, "SAILED", T0 - timedelta(hours=1))
    assert (await transition(client, ws, sid, "at_sea")).status_code == 200

    r = await transition(client, ws, sid, "arrived")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["milestone:ARRIVED"]
    await milestone(client, ws, sid, "ARRIVED", T0)
    for stage in ("arrived", "payment", "closed"):
        r = await transition(client, ws, sid, stage)
        assert r.status_code == 200, r.text

    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["stage"] == "closed"
    assert detail["allowed_transitions"] == []
    assert detail["risk_level"] == "on_track"

    # A closed shipment can't change.
    r = await client.post(TASKS, json=task_body(sid, title="Too late"), headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "shipment_closed"


async def test_planning_to_booking_needs_a_cargo_line(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    r = await transition(client, ws, s["id"], "booking")
    assert r.status_code == 409
    body = r.json()
    assert body["details"] == {
        "code": "guard_failed",
        "from": "planning",
        "to": "booking",
        "missing": ["cargo_lines"],
    }
    assert "cargo line" in body["detail"]


@pytest.mark.parametrize("to", ["docs", "customs", "at_sea", "arrived", "payment", "closed"])
async def test_skipping_stages_is_illegal(
    client: httpx.AsyncClient, ws: Workspace, to: str
) -> None:
    s = await make_shipment(client, ws)
    r = await transition(client, ws, s["id"], to)
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "illegal_transition"


async def test_same_stage_is_illegal(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    r = await transition(client, ws, s["id"], "planning")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "illegal_transition"


async def test_hold_needs_reason_and_resumes_to_previous_stage(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    await add_line(client, ws, sid)
    assert (await transition(client, ws, sid, "booking")).status_code == 200

    r = await transition(client, ws, sid, "on_hold")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["reason"]
    r = await transition(client, ws, sid, "on_hold", reason="   ")
    assert r.status_code == 422  # blank reason fails validation

    r = await transition(client, ws, sid, "on_hold", reason="Buyer asked to wait for LC")
    assert r.status_code == 200
    held = r.json()
    assert held["stage"] == "on_hold"
    assert held["previous_stage"] == "booking"
    assert held["hold_reason"] == "Buyer asked to wait for LC"

    # Only back to where it was (or cancelled).
    assert (await transition(client, ws, sid, "planning")).status_code == 409
    assert (await transition(client, ws, sid, "docs")).status_code == 409
    r = await transition(client, ws, sid, "booking")
    assert r.status_code == 200
    resumed = r.json()
    assert resumed["stage"] == "booking"
    assert resumed["previous_stage"] is None
    assert resumed["hold_reason"] is None


async def test_cancel_from_hold_and_nothing_after(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    assert (await transition(client, ws, sid, "on_hold", reason="Credit check")).status_code == 200
    assert (await transition(client, ws, sid, "cancelled")).status_code == 409
    r = await transition(client, ws, sid, "cancelled", reason="Buyer withdrew")
    assert r.status_code == 200
    assert r.json()["cancel_reason"] == "Buyer withdrew"
    r = await transition(client, ws, sid, "planning")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "shipment_closed"


async def test_transition_with_stale_if_match_is_412(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    r = await transition(client, ws, s["id"], "on_hold", reason="x", headers={"If-Match": 'W/"7"'})
    assert r.status_code == 412
    assert r.json()["details"] == {"current_version": 1}
    r = await transition(client, ws, s["id"], "on_hold", reason="x", headers={"If-Match": 'W/"1"'})
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"2"'


async def test_events_and_audit_follow_each_change(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    await add_line(client, ws, sid)
    await transition(client, ws, sid, "booking")
    timeline = (await client.get(f"{URL}/{sid}/timeline", headers=ws.headers())).json()
    types = [i["type"] for i in timeline["items"] if i["kind"] == "event"]
    assert types[:3] == ["shipment.stage_changed", "shipment.line_added", "shipment.created"]
    stage_event = timeline["items"][0]
    assert stage_event["label"] == "Stage changed"
    assert stage_event["payload"]["from"] == "planning"
    assert stage_event["payload"]["to"] == "booking"

    audit = await client.get(
        "/api/v1/audit",
        params={"subject_type": "shipment", "subject_id": sid},
        headers=ws.headers(),
    )
    assert audit.status_code == 200, audit.text
    summaries = [e["summary"] for e in audit.json()["items"]]
    assert any("Stage changed" in x for x in summaries)
    assert any(x.startswith("Created shipment") for x in summaries)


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
