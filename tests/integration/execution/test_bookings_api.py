"""Booking roll-over and cancel (SHP-06, SHP-08; ADR 0090) over HTTP on the real database."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
from sqlalchemy import text

from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import T0, URL, booked, call, iso, later
from tests.integration.shipments.helpers import system_ctx


def same_time(a: str, b: str) -> bool:
    return datetime.fromisoformat(a) == datetime.fromisoformat(b)


def rollover(**kw: object) -> dict[str, object]:
    return {
        "vessel_name": "SYNTHETIC BLUE",
        "voyage_no": "613W",
        "etd": later(17),
        "reason": "Carrier rolled the cargo: vessel full",
        **kw,
    }


async def pending_cutoff_timers(ws: Workspace, sid: str) -> set[str]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            text(
                "SELECT dedupe_key FROM timers WHERE subject_id = :sid AND status = 'pending'"
                " AND kind = 'shipment.cutoff_reminder'"
            ),
            {"sid": sid},
        )
        return {r[0] for r in rows}


async def test_rollover_keeps_history_and_moves_cutoffs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid, b = w["id"], w["booking"]
    old_si = datetime.fromisoformat(b["si_cutoff"])
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/milestones",
        {"code": "SAILED", "planned_at": b["etd"]},
    )
    before = await pending_cutoff_timers(ws, sid)
    assert before
    r = await client.post(
        f"{URL}/{sid}/bookings/{b['id']}/rollover", json=rollover(), headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    rolled = r.json()
    assert r.headers["etag"]
    assert rolled["vessel_name"] == "SYNTHETIC BLUE"
    assert rolled["voyage_no"] == "613W"
    assert rolled["booking_number"] == "BKG-SYN-1"
    assert rolled["status"] == "confirmed"
    # Cut-offs not given moved with the ETD (7 days later); the ETA kept its transit time.
    assert datetime.fromisoformat(rolled["si_cutoff"]) == old_si + timedelta(days=7)
    assert datetime.fromisoformat(rolled["eta"]) == datetime.fromisoformat(b["eta"]) + timedelta(
        days=7
    )
    history = rolled["rollovers"]
    assert len(history) == 1
    assert history[0]["from_vessel_name"] == "SYNTHETIC STAR"
    assert history[0]["to_voyage_no"] == "613W"
    assert history[0]["reason"].startswith("Carrier rolled")
    assert set(history[0]["cutoffs_after"]) == {"si", "vgm", "cy"}
    # Reminders follow the new cut-offs.
    after = await pending_cutoff_timers(ws, sid)
    assert after
    assert after.isdisjoint(before)
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert same_time(detail["etd"], rolled["etd"])
    assert detail["current_booking"]["rollovers"][0]["id"] == history[0]["id"]
    sailed = next(m for m in detail["milestones"] if m["code"] == "SAILED")
    assert same_time(sailed["planned_at"], rolled["etd"])
    assert sailed["revisions"][0]["source"] == "system"
    assert "Rolled to SYNTHETIC BLUE 613W" in sailed["revisions"][0]["remark"]
    events = (await client.get(f"{URL}/{sid}/timeline", headers=ws.headers())).json()["items"]
    assert any(e["type"] == "shipment.booking_rolled_over" for e in events)


async def test_rollover_takes_the_carriers_cutoffs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid, b = w["id"], w["booking"]
    vgm = later(15)
    body = rollover(vgm_cutoff=vgm, shift_cutoffs=False, eta=later(40))
    rolled = await call(client, ws, "POST", f"{URL}/{sid}/bookings/{b['id']}/rollover", body)
    assert same_time(rolled["vgm_cutoff"], vgm)
    assert same_time(rolled["si_cutoff"], b["si_cutoff"])  # not given, not shifted
    assert same_time(rolled["eta"], later(40))


async def test_rollover_refusals(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid, b = w["id"], w["booking"]
    url = f"{URL}/{sid}/bookings/{b['id']}/rollover"
    same = rollover(vessel_name=b["vessel_name"], voyage_no=b["voyage_no"], etd=b["etd"])
    r = await client.post(url, json=same, headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "rollover_unchanged"
    r = await client.post(url, json=rollover(), headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 412
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(url, json=rollover(), headers=viewer)).status_code == 403
    missing = f"{URL}/{sid}/bookings/01936f1e-0000-7000-8000-000000000000/rollover"
    assert (await client.post(missing, json=rollover(), headers=ws.headers())).status_code == 404
    # A newer booking makes this one history.
    newer = await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/bookings",
        {"carrier_id": b["carrier_id"], "vessel_name": "OTHER", "etd": later(30)},
        code=201,
    )
    r = await client.post(url, json=rollover(), headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "booking_not_current"
    # Cancelled bookings don't roll.
    await call(
        client, ws, "POST", f"{URL}/{sid}/bookings/{newer['id']}/cancel", {"reason": "Dropped"}
    )
    r = await client.post(
        f"{URL}/{sid}/bookings/{newer['id']}/rollover", json=rollover(), headers=ws.headers()
    )
    assert r.status_code == 409


async def test_no_rollover_once_sailed(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws, payment_method="advance")
    sid, b = w["id"], w["booking"]
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/transitions",
        {"track": "regulatory", "to": "not_applicable", "reason": "Synthetic: no customs"},
    )
    await call(
        client, ws, "POST", f"{URL}/{sid}/milestones", {"code": "SAILED", "actual_at": iso(T0)}
    )
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["tracks"]["ops"]["state"] == "sailed"
    r = await client.post(
        f"{URL}/{sid}/bookings/{b['id']}/rollover", json=rollover(), headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "already_sailed"


async def test_cancel_booking(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid, b = w["id"], w["booking"]
    url = f"{URL}/{sid}/bookings/{b['id']}/cancel"
    assert (await client.post(url, json={}, headers=ws.headers())).status_code == 422
    r = await client.post(url, json={"reason": "Buyer postponed"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "cancelled"
    assert out["cancel_reason"] == "Buyer postponed"
    assert out["cancelled_at"]
    assert out["is_current"] is False
    assert await pending_cutoff_timers(ws, sid) == set()
    detail = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert detail["current_booking"] is None
    r = await client.post(url, json={"reason": "again"}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "booking_cancelled"


async def test_closed_shipments_refuse(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid, b = w["id"], w["booking"]
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/transitions",
        {"track": "shipment", "to": "cancelled", "reason": "Synthetic"},
    )
    r = await client.post(
        f"{URL}/{sid}/bookings/{b['id']}/cancel", json={"reason": "x"}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "shipment_closed"


async def test_other_workspace_sees_nothing(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await booked(client, ws)
    url = f"{URL}/{w['id']}/bookings/{w['booking']['id']}/rollover"
    r = await client.post(url, json=rollover(), headers=other_ws.headers())
    assert r.status_code == 404


async def test_one_proposal_one_version_one_audit_entry(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid, b = w["id"], w["booking"]
    before = (await call(client, ws, "GET", f"{URL}/{sid}"))["version"]
    r = await client.post(
        f"{URL}/{sid}/bookings/{b['id']}/rollover",
        json=rollover(),
        headers={**ws.headers(), "If-Match": f'W/"{before}"'},
    )
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == f'W/"{before + 1}"'
    audit = await call(client, ws, "GET", f"/api/v1/audit?subject_type=shipment&subject_id={sid}")
    rolled = [e for e in audit["items"] if "rolled" in e["summary"].lower()]
    assert len(rolled) == 1
    assert rolled[0]["changes"]["booking.vessel_name"] == {
        "from": "SYNTHETIC STAR",
        "to": "SYNTHETIC BLUE",
    }
