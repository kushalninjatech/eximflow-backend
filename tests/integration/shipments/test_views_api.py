"""Gantt timeline, calendar (tenant time zone), map lanes; view preferences and saved views."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    T0,
    TASKS,
    URL,
    add_booking,
    add_line,
    iso,
    make_party,
    make_shipment,
    task_body,
)

# ---------------------------------------------------------------- Gantt


async def test_gantt_bars_span_cutoffs_to_eta(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    etd = T0 + timedelta(days=10)
    b = await add_booking(client, ws, s["id"], etd=etd)
    params = {"from": iso(T0), "to": iso(T0 + timedelta(days=60))}
    r = await client.get(f"{URL}/timeline", params=params, headers=ws.headers())
    assert r.status_code == 200, r.text
    bars = r.json()["bars"]
    assert len(bars) == 1
    bar = bars[0]
    assert bar["ref"] == s["ref"]
    assert bar["customer_name"] == "Synthetic Buyer GmbH"
    assert bar["start"] == b["si_cutoff"].replace("+00:00", "Z") or bar["start"] == b["si_cutoff"]
    assert datetime.fromisoformat(bar["start"]) == datetime.fromisoformat(b["si_cutoff"])
    assert datetime.fromisoformat(bar["end"]) == datetime.fromisoformat(b["eta"])
    assert [c["kind"] for c in bar["cutoffs"]] == ["si", "vgm", "cy"]
    assert bar["phase"] == "planning"
    assert bar["tracks"]["ops"]["state"] == "planning"
    assert bar["stage"] == "planning"

    later = {"from": iso(T0 + timedelta(days=100)), "to": iso(T0 + timedelta(days=120))}
    assert (await client.get(f"{URL}/timeline", params=later, headers=ws.headers())).json()[
        "bars"
    ] == []
    # A shipment that spans the whole window is included.
    inside = {"from": iso(etd + timedelta(days=2)), "to": iso(etd + timedelta(days=3))}
    spanning = (await client.get(f"{URL}/timeline", params=inside, headers=ws.headers())).json()
    assert [x["ref"] for x in spanning["bars"]] == [s["ref"]]


async def test_gantt_window_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    too_long = {"from": iso(T0), "to": iso(T0 + timedelta(days=181))}
    assert (
        await client.get(f"{URL}/timeline", params=too_long, headers=ws.headers())
    ).status_code == 400
    backwards = {"from": iso(T0), "to": iso(T0 - timedelta(days=1))}
    assert (
        await client.get(f"{URL}/timeline", params=backwards, headers=ws.headers())
    ).status_code == 400
    missing = await client.get(f"{URL}/timeline", headers=ws.headers())
    assert missing.status_code == 422


# ---------------------------------------------------------------- calendar


async def test_calendar_week_in_tenant_time_zone(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.patch(
        "/api/v1/workspace", json={"timezone": "Asia/Kolkata"}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    # ISO week 2030-W10 is Monday 4 March 2030 .. Sunday 10 March (IST, UTC+05:30).
    monday_ist = datetime(2030, 3, 4, tzinfo=UTC) - timedelta(hours=5, minutes=30)
    etd = datetime(2030, 3, 5, 20, 0, tzinfo=UTC)  # Wednesday 01:30 IST
    s = await make_shipment(client, ws)
    await add_booking(
        client,
        ws,
        s["id"],
        etd=etd,
        eta=iso(datetime(2030, 3, 30, tzinfo=UTC)),
        si_cutoff=iso(datetime(2030, 3, 3, 19, 0, tzinfo=UTC)),  # Monday 00:30 IST
        vgm_cutoff=iso(datetime(2030, 3, 3, 18, 0, tzinfo=UTC)),  # Sunday 23:30 IST, before
        cy_cutoff=iso(datetime(2030, 3, 10, 18, 29, tzinfo=UTC)),  # Sunday 23:59 IST, last day
    )
    r = await client.post(
        TASKS,
        json=task_body(
            s["id"], title="Book survey", due_at=iso(datetime(2030, 3, 8, 6, 0, tzinfo=UTC))
        ),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    r = await client.get(f"{URL}/calendar", params={"week": "2030-W10"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    cal = r.json()
    assert cal["week"] == "2030-W10"
    assert cal["timezone"] == "Asia/Kolkata"
    assert datetime.fromisoformat(cal["start"]) == monday_ist
    assert [d["date"] for d in cal["days"]] == [f"2030-03-{d:02d}" for d in range(4, 11)]
    by_day = {
        d["date"]: [(i["kind"], i.get("cutoff_kind")) for i in d["items"]] for d in cal["days"]
    }
    assert by_day["2030-03-04"] == [("cutoff", "si")]
    assert by_day["2030-03-06"] == [("sailing", None)]
    assert by_day["2030-03-08"] == [("task_due", None)]
    assert by_day["2030-03-10"] == [("cutoff", "cy")]
    assert all(not by_day[d] for d in ("2030-03-05", "2030-03-07", "2030-03-09"))
    task_item = cal["days"][4]["items"][0]
    assert task_item["label"] == "Book survey"
    assert task_item["ref"] == s["ref"]


async def test_calendar_defaults_to_this_week_and_rejects_bad_weeks(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(f"{URL}/calendar", headers=ws.headers())
    assert r.status_code == 200
    assert len(r.json()["days"]) == 7
    assert r.json()["timezone"] == "UTC"
    for week in ("2030-10", "2030-W60", "W10-2030"):
        r = await client.get(f"{URL}/calendar", params={"week": week}, headers=ws.headers())
        assert r.status_code == 400, week


# ---------------------------------------------------------------- map


@pytest.fixture
async def synthetic_ports(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """Two ports with coordinates (and their countries). Inserted only if missing and removed only
    if we added them, so the reference loader tests see the tables as they expect."""
    rows = [
        ("INNSA", "Nhava Sheva", "IN", "18.95", "72.95"),
        ("DEHAM", "Hamburg", "DE", "53.51667", "9.93333"),
    ]
    added: list[str] = []
    countries: list[str] = []
    async with owner_engine.begin() as conn:
        for iso2, iso3, name in (("IN", "IND", "India"), ("DE", "DEU", "Germany")):
            res = await conn.execute(
                text(
                    "INSERT INTO countries (iso2, iso3, name) VALUES (:a, :b, :n)"
                    " ON CONFLICT DO NOTHING RETURNING iso2"
                ),
                {"a": iso2, "b": iso3, "n": name},
            )
            if res.first() is not None:
                countries.append(iso2)
        for code, name, country, lat, lon in rows:
            res = await conn.execute(
                text(
                    "INSERT INTO ports (unlocode, name, name_ascii, country_code, function_code,"
                    " is_seaport, is_rail, is_road, is_airport, is_icd, latitude, longitude,"
                    " coordinates_source) VALUES (:u, :n, :n, :c, '1-------', true, false,"
                    " false, false, false, CAST(:lat AS numeric), CAST(:lon AS numeric),"
                    " 'unlocode') ON CONFLICT (unlocode) DO NOTHING RETURNING unlocode"
                ),
                {"u": code, "n": name, "c": country, "lat": lat, "lon": lon},
            )
            if res.first() is not None:
                added.append(code)
    yield
    async with owner_engine.begin() as conn:
        if added:
            await conn.execute(
                text("DELETE FROM ports WHERE unlocode = ANY(:codes)"), {"codes": added}
            )
        if countries:
            await conn.execute(
                text("DELETE FROM countries WHERE iso2 = ANY(:codes)"), {"codes": countries}
            )


async def test_map_lanes_with_port_coordinates(
    client: httpx.AsyncClient, ws: Workspace, synthetic_ports: None
) -> None:
    customer = await make_party(client, ws)
    await make_shipment(client, ws, customer)
    await make_shipment(client, ws, customer)
    await make_shipment(client, ws, customer, pol="INNSA", pod="USNYC")
    await make_shipment(client, ws, customer, pol=None, pod=None)
    cancelled = await make_shipment(client, ws, customer, pod="AEJEA")
    await client.post(
        f"{URL}/{cancelled['id']}/transitions",
        json={"track": "shipment", "to": "cancelled", "reason": "Synthetic"},
        headers=ws.headers(),
    )
    r = await client.get(f"{URL}/map", headers=ws.headers())
    assert r.status_code == 200
    m = r.json()
    assert m["unplaced_count"] == 1
    assert [
        (lane["pol"]["unlocode"], lane["pod"]["unlocode"], lane["shipment_count"])
        for lane in m["lanes"]
    ] == [
        ("INNSA", "DEHAM", 2),
        ("INNSA", "USNYC", 1),
    ]
    first = m["lanes"][0]
    assert first["pol"]["latitude"] == pytest.approx(18.95)
    assert first["pod"]["name"] == "Hamburg"
    assert len(first["shipments"]) == 2
    # Ports missing from the reference table still give a lane, without coordinates.
    unknown = m["lanes"][1]["pod"]
    if unknown["name"] is None:
        assert unknown["latitude"] is None


# ---------------------------------------------------------------- view preferences

PREF = "/api/v1/me/view-preferences"
TEAM = "/api/v1/view-preferences"


async def test_preferences_default_then_persist_per_user(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.get(f"{PREF}/shipments", headers=ws.headers())
    assert r.status_code == 200
    assert r.json() == {
        "page": "shipments",
        "layout": "list",
        "group_by": "phase",
        "filters": {},
        "show_empty": False,
        "source": "default",
        "updated_at": None,
    }
    body = {
        "layout": "board",
        "group_by": "risk",
        "filters": {"phase": ["pre_shipment"], "ops": ["booked"], "trade_direction": "export"},
        "show_empty": True,
    }
    r = await client.put(f"{PREF}/shipments", json=body, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "user"
    again = (await client.get(f"{PREF}/shipments", headers=ws.headers())).json()
    assert {k: again[k] for k in body} == body
    # Overwrite, not duplicate.
    body2 = {**body, "layout": "calendar"}
    assert (await client.put(f"{PREF}/shipments", json=body2, headers=ws.headers())).json()[
        "layout"
    ] == "calendar"

    # Another member doesn't see my settings; another page isn't affected.
    ops = await ws.add_member(Role.OPS)
    assert (await client.get(f"{PREF}/shipments", headers=ops)).json()["source"] == "default"
    assert (await client.get(f"{PREF}/orders", headers=ws.headers())).json()["source"] == "default"


async def test_team_default_applies_until_a_user_chooses(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    viewer = await ws.add_member(Role.VIEWER)
    team = {"layout": "timeline", "group_by": "customer", "filters": {}, "show_empty": False}
    assert (await client.put(f"{TEAM}/shipments/team", json=team, headers=ops)).status_code == 403
    r = await client.put(f"{TEAM}/shipments/team", json=team, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "team"
    for headers in (ops, viewer):
        got = (await client.get(f"{PREF}/shipments", headers=headers)).json()
        assert (got["source"], got["layout"]) == ("team", "timeline")
    assert (await client.get(f"{TEAM}/shipments/team", headers=viewer)).json()[
        "layout"
    ] == "timeline"

    mine = {"layout": "map", "group_by": None, "filters": {}, "show_empty": False}
    await client.put(f"{PREF}/shipments", json=mine, headers=viewer)
    assert (await client.get(f"{PREF}/shipments", headers=viewer)).json()["layout"] == "map"
    reset = await client.delete(f"{PREF}/shipments", headers=viewer)
    assert reset.status_code == 200
    assert (reset.json()["source"], reset.json()["layout"]) == ("team", "timeline")


async def test_preferences_are_per_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    body = {"layout": "board", "group_by": "phase", "filters": {}, "show_empty": True}
    await client.put(f"{TEAM}/shipments/team", json=body, headers=ws.headers())
    got = (await client.get(f"{PREF}/shipments", headers=other_ws.headers())).json()
    assert got["source"] == "default"


@pytest.mark.parametrize(
    ("page", "body"),
    [
        ("nowhere", {"layout": "list"}),
        ("shipments", {"layout": "kanban"}),
        ("shipments", {"group_by": "Stage!"}),
        ("shipments", {"filters": {"q": "x" * 9000}}),
        ("shipments", {"layout": "list", "colour": "red"}),
    ],
)
async def test_preference_validation(
    client: httpx.AsyncClient, ws: Workspace, page: str, body: dict[str, object]
) -> None:
    r = await client.put(f"{PREF}/{page}", json=body, headers=ws.headers())
    assert r.status_code == 422


# ---------------------------------------------------------------- saved views

SAVED = "/api/v1/saved-views"


async def test_saved_views_user_and_team_scope(client: httpx.AsyncClient, ws: Workspace) -> None:
    ops = await ws.add_member(Role.OPS)
    r = await client.post(
        SAVED,
        json={"page": "shipments", "name": "My at-risk", "filters": {"risk": ["blocking"]}},
        headers=ops,
    )
    assert r.status_code == 201, r.text
    mine = r.json()
    assert mine["scope"] == "user"
    assert r.headers["etag"] == 'W/"1"'

    # The owner can't see an ops member's personal view.
    assert (await client.get(f"{SAVED}/{mine['id']}", headers=ws.headers())).status_code == 404
    assert (await client.get(SAVED, headers=ws.headers())).json() == []

    # Team views: only admins create or change them; everyone sees them.
    team_body = {"page": "shipments", "name": "Team board", "scope": "team", "layout": "board"}
    assert (await client.post(SAVED, json=team_body, headers=ops)).status_code == 403
    r = await client.post(SAVED, json=team_body, headers=ws.headers())
    assert r.status_code == 201
    team = r.json()
    assert team["owner_user_id"] is None
    names = [
        v["name"]
        for v in (await client.get(SAVED, params={"page": "shipments"}, headers=ops)).json()
    ]
    assert names == ["Team board", "My at-risk"]
    assert (await client.get(SAVED, params={"page": "orders"}, headers=ops)).json() == []
    r = await client.patch(
        f"{SAVED}/{team['id']}", json={"name": "x"}, headers={**ops, "If-Match": 'W/"1"'}
    )
    assert r.status_code == 403
    r = await client.delete(f"{SAVED}/{team['id']}", headers={**ops, "If-Match": 'W/"1"'})
    assert r.status_code == 403


async def test_saved_view_update_and_delete_use_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    v = (
        await client.post(SAVED, json={"page": "shipments", "name": "Draft"}, headers=ws.headers())
    ).json()
    url = f"{SAVED}/{v['id']}"
    assert (await client.patch(url, json={"name": "x"}, headers=ws.headers())).status_code == 428
    r = await client.patch(
        url,
        json={"name": "Renamed", "layout": "map"},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200
    assert (r.json()["name"], r.json()["layout"], r.json()["version"]) == ("Renamed", "map", 2)
    r = await client.patch(url, json={"name": "x"}, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 412
    r = await client.patch(
        url, json={"filters": None}, headers={**ws.headers(), "If-Match": 'W/"2"'}
    )
    assert r.status_code == 422
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    r = await client.delete(url, headers={**ws.headers(), "If-Match": 'W/"2"'})
    assert r.status_code == 204
    assert (await client.get(url, headers=ws.headers())).status_code == 404


async def test_saved_views_are_per_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    team = (
        await client.post(
            SAVED,
            json={"page": "shipments", "name": "Team", "scope": "team"},
            headers=ws.headers(),
        )
    ).json()
    assert (
        await client.get(f"{SAVED}/{team['id']}", headers=other_ws.headers())
    ).status_code == 404
    assert (await client.get(SAVED, headers=other_ws.headers())).json() == []


async def test_board_from_a_saved_view(client: httpx.AsyncClient, ws: Workspace) -> None:
    """A view's filters map onto the list query (what the board does)."""
    s = await make_shipment(client, ws)
    await add_line(client, ws, s["id"])
    view = (
        await client.post(
            SAVED,
            json={
                "page": "shipments",
                "name": "Planning board",
                "layout": "board",
                "group_by": "phase",
                "filters": {"phase": ["planning"]},
            },
            headers=ws.headers(),
        )
    ).json()
    r = await client.get(
        URL,
        params={"group_by": view["group_by"], "phase": view["filters"]["phase"]},
        headers=ws.headers(),
    )
    assert r.json()["groups"][0]["count"] == 1
