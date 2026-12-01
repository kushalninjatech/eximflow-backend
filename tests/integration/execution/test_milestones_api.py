"""Milestones changed and removed, with their revision history (SHP-15, ADR 0090)."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx

from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import T0, URL, booked, call, iso, later


def same(a: str | None, b: str) -> bool:
    return a is not None and datetime.fromisoformat(a) == datetime.fromisoformat(b)


async def test_revised_eta_keeps_history_and_moves_the_shipment_eta(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    m = await call(
        client, ws, "POST", f"{URL}/{sid}/milestones", {"code": "ARRIVED", "planned_at": later(30)}
    )
    assert m["revisions"] == []
    r = await client.patch(
        f"{URL}/{sid}/milestones/{m['id']}",
        json={"planned_at": later(33), "remark": "Carrier advised a 3-day delay"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    revised = r.json()
    assert same(revised["planned_at"], later(33))
    rev = revised["revisions"][0]
    assert same(rev["planned_before"], later(30))
    assert same(rev["planned_after"], later(33))
    assert rev["remark"] == "Carrier advised a 3-day delay"
    assert rev["source"] == "manual"
    assert rev["actor_type"] == "human"
    shipment = await call(client, ws, "GET", f"{URL}/{sid}")
    assert same(shipment["eta"], later(33))
    # Recording the code again is a revision too.
    again = await call(
        client, ws, "POST", f"{URL}/{sid}/milestones", {"code": "ARRIVED", "planned_at": later(35)}
    )
    assert len(again["revisions"]) == 2
    listed = await call(client, ws, "GET", f"{URL}/{sid}/milestones")
    assert len(next(x for x in listed if x["code"] == "ARRIVED")["revisions"]) == 2
    # No change, no revision, no version bump.
    version = shipment["version"]
    await call(client, ws, "PATCH", f"{URL}/{sid}/milestones/{m['id']}", {"planned_at": later(35)})
    assert (await call(client, ws, "GET", f"{URL}/{sid}"))["version"] == version + 1


async def test_milestone_update_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    m = await call(
        client, ws, "POST", f"{URL}/{sid}/milestones", {"code": "GATE_IN", "planned_at": later(5)}
    )
    url = f"{URL}/{sid}/milestones/{m['id']}"
    future = iso(T0 + timedelta(days=2))
    r = await client.patch(url, json={"actual_at": future}, headers=ws.headers())
    assert r.status_code == 400
    r = await client.patch(url, json={"planned_at": None}, headers=ws.headers())
    assert r.status_code == 400  # a milestone keeps a planned or an actual time
    r = await client.patch(
        url, json={"planned_at": None, "actual_at": iso(T0)}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert r.json()["planned_at"] is None
    eta = await call(
        client, ws, "POST", f"{URL}/{sid}/milestones", {"code": "ARRIVED", "planned_at": later(30)}
    )
    before_etd = iso(T0 + timedelta(days=1))
    r = await client.patch(
        f"{URL}/{sid}/milestones/{eta['id']}", json={"planned_at": before_etd}, headers=ws.headers()
    )
    assert r.status_code == 400  # the ETA can't be before the ETD
    r = await client.patch(url, json={"remark": "x"}, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 412
    missing = f"{URL}/{sid}/milestones/01936f1e-0000-7000-8000-000000000000"
    assert (
        await client.patch(missing, json={"note": "x"}, headers=ws.headers())
    ).status_code == 404


async def test_remove_a_milestone(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    m = await call(
        client, ws, "POST", f"{URL}/{sid}/milestones", {"code": "CARGO_READY", "actual_at": iso(T0)}
    )
    detail = await call(client, ws, "GET", f"{URL}/{sid}")
    assert detail["tracks"]["ops"]["state"] == "cargo_ready"
    r = await client.delete(f"{URL}/{sid}/milestones/{m['id']}", headers=ws.headers())
    assert r.status_code == 204, r.text
    assert await call(client, ws, "GET", f"{URL}/{sid}/milestones") == []
    # Derivation is forward-only: a person moves the track back with a reason (ADR 0072 §4).
    detail = await call(client, ws, "GET", f"{URL}/{sid}")
    assert detail["tracks"]["ops"]["state"] == "cargo_ready"
    assert (
        await client.delete(f"{URL}/{sid}/milestones/{m['id']}", headers=ws.headers())
    ).status_code == 404
    events = (await call(client, ws, "GET", f"{URL}/{sid}/timeline"))["items"]
    removed = next(e for e in events if e["type"] == "shipment.milestone_removed")
    assert removed["payload"]["code"] == "CARGO_READY"


async def test_only_a_persons_revision_moves_the_eta(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Live tracking moves the ETA itself (ScheduleUpdated measures the delay, ADR 0056)."""
    w = await booked(client, ws)
    sid = w["id"]
    eta = (await call(client, ws, "GET", f"{URL}/{sid}"))["eta"]
    m = await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/milestones",
        {"code": "ARRIVED", "planned_at": later(40), "source": "carrier_api"},
    )
    assert same((await call(client, ws, "GET", f"{URL}/{sid}"))["eta"], eta)
    await call(
        client,
        ws,
        "PATCH",
        f"{URL}/{sid}/milestones/{m['id']}",
        {"planned_at": later(41), "source": "carrier_api"},
    )
    assert same((await call(client, ws, "GET", f"{URL}/{sid}"))["eta"], eta)
    revised = await call(
        client, ws, "PATCH", f"{URL}/{sid}/milestones/{m['id']}", {"planned_at": later(42)}
    )
    assert revised["source"] == "manual"
    assert same((await call(client, ws, "GET", f"{URL}/{sid}"))["eta"], later(42))
