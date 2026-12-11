"""The trip's destination address (#639): postal code, ISO 3166-2 region and distance on inland
trips, through the API. Synthetic data only."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import URL, make_shipment
from tests.integration.shipments.test_inland_trips_api import patch_trip, post_trip, trip_body

DESTINATION = {"to_postal_code": " 361 008 ", "to_region": "in-gj", "distance_km": 312}


async def _trips(client: httpx.AsyncClient, ws: Workspace, sid: str) -> list[dict[str, object]]:
    r = await client.get(f"{URL}/{sid}/trips", headers=ws.headers())
    assert r.status_code == 200, r.text
    return list(r.json())


async def test_ac1_trip_destination_fields(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]

    # Create: stored and returned trimmed and upper-cased.
    trip = await post_trip(client, ws, sid, **DESTINATION)
    assert (trip["to_postal_code"], trip["to_region"], trip["distance_km"]) == (
        "361 008",
        "IN-GJ",
        312,
    )
    [listed] = await _trips(client, ws, sid)
    assert (listed["to_postal_code"], listed["to_region"], listed["distance_km"]) == (
        "361 008",
        "IN-GJ",
        312,
    )

    # A trip without them reads null.
    bare = await post_trip(client, ws, sid)
    assert (bare["to_postal_code"], bare["to_region"], bare["distance_km"]) == (None, None, None)

    # Patch: set on the bare trip.
    r = await patch_trip(client, ws, sid, bare, DESTINATION)
    assert r.status_code == 200, r.text
    bare = r.json()
    assert (bare["to_postal_code"], bare["to_region"], bare["distance_km"]) == (
        "361 008",
        "IN-GJ",
        312,
    )

    # Patch: null clears each; fields not sent stay.
    r = await patch_trip(client, ws, sid, trip, {"to_postal_code": None})
    assert r.status_code == 200, r.text
    trip = r.json()
    assert (trip["to_postal_code"], trip["to_region"], trip["distance_km"]) == (
        None,
        "IN-GJ",
        312,
    )
    r = await patch_trip(client, ws, sid, trip, {"to_region": None, "distance_km": None})
    assert r.status_code == 200, r.text
    trip = r.json()
    assert (trip["to_postal_code"], trip["to_region"], trip["distance_km"]) == (None, None, None)

    # Bad values: 422 on create and patch, nothing stored.
    for bad in (
        {"to_region": "Gujarat"},
        {"to_region": "IN_GJ"},
        {"distance_km": -1},
        {"distance_km": 10001},
        {"to_postal_code": "361#008"},
        {"to_postal_code": "1" * 17},
    ):
        r = await client.post(f"{URL}/{sid}/trips", json=trip_body(**bad), headers=ws.headers())
        assert r.status_code == 422, (bad, r.text)
        r = await patch_trip(client, ws, sid, trip, bad)
        assert r.status_code == 422, (bad, r.text)
    assert len(await _trips(client, ws, sid)) == 2
    [first] = [t for t in await _trips(client, ws, sid) if t["id"] == trip["id"]]
    assert first["to_region"] is None
    assert first["version"] == trip["version"]

    # Edges: distance 0 and 10000 are taken.
    r = await patch_trip(client, ws, sid, trip, {"distance_km": 0})
    assert r.status_code == 200, r.text
    assert r.json()["distance_km"] == 0
    r = await patch_trip(client, ws, sid, r.json(), {"distance_km": 10000})
    assert r.status_code == 200, r.text
    assert r.json()["distance_km"] == 10000


async def test_ac2_isolation_and_permission(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid, **DESTINATION)

    # Tenant B: 404 on A's trip (by A's shipment and by B's own), nothing changes.
    r = await client.patch(
        f"{URL}/{sid}/trips/{trip['id']}",
        json={"to_region": "IN-MH"},
        headers={**other_ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404
    mine = await make_shipment(client, other_ws)
    r = await client.patch(
        f"{URL}/{mine['id']}/trips/{trip['id']}",
        json={"to_region": "IN-MH"},
        headers={**other_ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404

    # A role without trade:write: 403, nothing changes.
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.patch(
        f"{URL}/{sid}/trips/{trip['id']}",
        json={"to_region": "IN-MH", "distance_km": 1},
        headers={**viewer, "If-Match": 'W/"1"'},
    )
    assert r.status_code == 403

    [after] = await _trips(client, ws, sid)
    assert (after["to_region"], after["distance_km"], after["version"]) == ("IN-GJ", 312, 1)
