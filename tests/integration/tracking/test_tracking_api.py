"""Tracking API: subscribe / unsubscribe per shipment, the tracking view, the map overlay."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import httpx

from app.clients.tracking.base import VesselPosition
from app.core.constants import Role
from app.core.tracking_constants import EventClassifier, LocationRole
from tests.integration.conftest import Workspace
from tests.integration.tracking.api_support import CONTAINER, T0, URL, booked_shipment
from tests.integration.tracking.support import activate, event, ingest, registry


def subs_url(sid: str) -> str:
    return f"{URL}/{sid}/tracking/subscriptions"


async def test_subscribe_list_and_unsubscribe(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await booked_shipment(client, ws)
    r = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "container", "ref_value": "csqu 305438 3", "carrier_scac": "synl"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    sub = r.json()
    assert sub["ref_value"] == CONTAINER
    assert sub["carrier_scac"] == "SYNL"
    assert sub["provider"] == "fake"
    assert sub["status"] == "pending"
    assert sub["status_label"] == "Starting"
    # Linked to the container on the shipment by its number.
    assert sub["container_id"] is not None

    again = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "container", "ref_value": CONTAINER},
        headers=ws.headers(),
    )
    assert again.status_code == 201
    assert again.json()["id"] == sub["id"]

    listed = (await client.get(subs_url(s["id"]), headers=ws.headers())).json()
    assert [x["id"] for x in listed] == [sub["id"]]

    # Never registered at the provider: stops at once.
    r = await client.delete(f"{subs_url(s['id'])}/{sub['id']}", headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["status"] == "stopped"
    r = await client.delete(f"{subs_url(s['id'])}/{sub['id']}", headers=ws.headers())
    assert r.json()["status"] == "stopped"

    # Subscribing again starts over.
    again = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "container", "ref_value": CONTAINER},
        headers=ws.headers(),
    )
    assert again.json()["status"] == "pending"


async def test_registered_subscription_stops_through_the_worker(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await booked_shipment(client, ws)
    sub = (
        await client.post(
            subs_url(s["id"]),
            json={"ref_type": "booking", "ref_value": "SYNBK1"},
            headers=ws.headers(),
        )
    ).json()
    await activate(ws, uuid.UUID(sub["id"]))
    r = await client.delete(f"{subs_url(s['id'])}/{sub['id']}", headers=ws.headers())
    assert r.json()["status"] == "stopping"


async def test_subscribe_validation_and_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await booked_shipment(client, ws)
    bad_check_digit = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "container", "ref_value": "CSQU3054384"},
        headers=ws.headers(),
    )
    assert bad_check_digit.status_code == 422
    unknown_field = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "booking", "ref_value": "B1", "to": "x"},
        headers=ws.headers(),
    )
    assert unknown_field.status_code == 422
    missing = await client.post(
        subs_url(str(uuid.uuid4())),
        json={"ref_type": "booking", "ref_value": "B12"},
        headers=ws.headers(),
    )
    assert missing.status_code == 404
    container = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "booking", "ref_value": "B12", "container_id": str(uuid.uuid4())},
        headers=ws.headers(),
    )
    assert container.status_code == 404
    provider = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "booking", "ref_value": "B12", "provider": "dcsa"},
        headers=ws.headers(),
    )
    assert provider.status_code == 400
    gone = await client.delete(f"{subs_url(s['id'])}/{uuid.uuid4()}", headers=ws.headers())
    assert gone.status_code == 404


async def test_viewers_read_but_cannot_subscribe(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await booked_shipment(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(
        subs_url(s["id"]), json={"ref_type": "booking", "ref_value": "B12"}, headers=viewer
    )
    assert r.status_code == 403
    assert (await client.get(f"{URL}/{s['id']}/tracking", headers=viewer)).status_code == 200
    assert (await client.get(f"{URL}/{s['id']}/tracking")).status_code == 401


async def test_other_tenants_cannot_see_or_subscribe(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    s = await booked_shipment(client, ws)
    assert (
        await client.get(f"{URL}/{s['id']}/tracking", headers=other_ws.headers())
    ).status_code == 404
    r = await client.post(
        subs_url(s["id"]),
        json={"ref_type": "booking", "ref_value": "B12"},
        headers=other_ws.headers(),
    )
    assert r.status_code == 404


async def test_tracking_view_and_map(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await booked_shipment(client, ws)
    sub = (
        await client.post(
            subs_url(s["id"]),
            json={"ref_type": "container", "ref_value": CONTAINER},
            headers=ws.headers(),
        )
    ).json()
    sid = uuid.UUID(sub["id"])
    await activate(ws, sid)
    loaded = T0 - timedelta(days=2)
    position = VesselPosition(
        vessel_name="SYNTHETIC STAR",
        vessel_imo="9000001",
        latitude=Decimal("18.5"),
        longitude=Decimal("72.1"),
        position_at=T0 - timedelta(hours=1),
    )
    await ingest(
        ws,
        sid,
        [
            event("LOAD", loaded),
            event(
                "ARRI",
                T0 + timedelta(days=30),
                role=LocationRole.DESTINATION,
                cls=EventClassifier.EST,
            ),
        ],
        at=T0,
        positions=(position,),
        reg=registry(),
    )
    r = await client.get(f"{URL}/{s['id']}/tracking", headers=ws.headers())
    assert r.status_code == 200, r.text
    view = r.json()
    assert [e["event_code"] for e in view["events"]] == ["LOAD", "ARRI"]
    assert view["events"][0]["label"] == "Loaded on vessel"
    assert view["events"][0]["container_number"] == CONTAINER
    assert view["latest_position"]["latitude"] == 18.5
    assert view["subscriptions"][0]["last_event_at"] is not None
    assert view["free_time"] == []
    assert view["open_exceptions"] == 0

    m = (await client.get(f"{URL}/map", headers=ws.headers())).json()
    shipment = next(x for lane in m["lanes"] for x in lane["shipments"] if x["id"] == s["id"])
    assert shipment["vessel_position"]["vessel_name"] == "SYNTHETIC STAR"
    assert shipment["latest_event"]["event_code"] == "LOAD"
