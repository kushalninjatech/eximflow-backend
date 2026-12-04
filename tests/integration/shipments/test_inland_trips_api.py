"""Inland trips of a shipment through the API (ADR 0350, ticket #186): every AC."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    T0,
    URL,
    iso,
    make_party,
    make_shipment,
    transition,
)
from tests.integration.shipments.helpers import system_ctx


def trip_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "leg": "pre_carriage",
        "transporter_name": "Synthetic Roadways",
        "vehicle_number": "XX-01-AB-1234",
        "consignment_note_no": "LR-2026-0042",
        "transport_permit_no": "EWB-1234",
        "from_place": "Factory, Synthetic City",
        "to_place": "Port terminal",
        "planned_departure_at": iso(T0 + timedelta(days=3)),
    }
    body.update(overrides)
    return body


async def make_container(client: httpx.AsyncClient, ws: Workspace, sid: str) -> str:
    r = await client.post(f"{URL}/{sid}/containers", json={}, headers=ws.headers())
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def post_trip(
    client: httpx.AsyncClient, ws: Workspace, sid: str, **overrides: Any
) -> dict[str, Any]:
    r = await client.post(f"{URL}/{sid}/trips", json=trip_body(**overrides), headers=ws.headers())
    assert r.status_code == 201, r.text
    return dict(r.json())


async def patch_trip(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    trip: dict[str, Any],
    body: dict[str, Any],
    *,
    version: int | None = None,
) -> httpx.Response:
    v = trip["version"] if version is None else version
    return await client.patch(
        f"{URL}/{sid}/trips/{trip['id']}",
        json=body,
        headers={**ws.headers(), "If-Match": f'W/"{v}"'},
    )


async def shipment_version(client: httpx.AsyncClient, ws: Workspace, sid: str) -> int:
    return int((await client.get(f"{URL}/{sid}", headers=ws.headers())).json()["version"])


async def count(ws: Workspace, sql: str, **params: object) -> int:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return int((await s.execute(text(sql), params)).scalar_one())


async def test_ac1_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    cid = await make_container(client, ws, sid)
    before = await shipment_version(client, ws, sid)
    audit0 = await count(
        ws, "SELECT count(*) FROM audit_log WHERE subject_id = :id", id=uuid.UUID(sid)
    )

    r = await client.post(
        f"{URL}/{sid}/trips",
        json=trip_body(container_ids=[cid]),
        headers=ws.headers(),
    )

    assert r.status_code == 201, r.text
    trip = r.json()
    assert trip["status"] == "planned"
    assert trip["version"] == 1
    assert trip["departed_at"] is None
    assert trip["container_ids"] == [cid]
    assert trip["shipment_id"] == sid
    assert trip["transporter_name"] == "Synthetic Roadways"
    assert r.headers["ETag"] == 'W/"1"'
    assert await shipment_version(client, ws, sid) == before + 1
    audit1 = await count(
        ws, "SELECT count(*) FROM audit_log WHERE subject_id = :id", id=uuid.UUID(sid)
    )
    assert audit1 == audit0 + 1
    assert (
        await count(
            ws,
            "SELECT count(*) FROM domain_events WHERE subject_id = :id"
            " AND type = 'shipment.trip_recorded' AND payload->>'trip_id' = :trip",
            id=uuid.UUID(sid),
            trip=trip["id"],
        )
        == 1
    )


async def test_ac1_party_transporter_name_comes_from_the_party(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    party = await make_party(
        client, ws, name="Synthetic Truckers Ltd", roles=["trucker"], country="IN"
    )
    trip = await post_trip(client, ws, sid, transporter_name=None, transporter_party_id=party)
    assert trip["transporter_party_id"] == party
    assert trip["transporter_name"] == "Synthetic Truckers Ltd"


async def test_ac2_list_order(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    cid = await make_container(client, ws, sid)
    late = await post_trip(client, ws, sid, planned_departure_at=iso(T0 + timedelta(days=9)))
    early = await post_trip(
        client, ws, sid, planned_departure_at=iso(T0 + timedelta(days=2)), container_ids=[cid]
    )
    undated_a = await post_trip(client, ws, sid, planned_departure_at=None, leg="on_carriage")
    undated_b = await post_trip(client, ws, sid, planned_departure_at=None)
    cancelled = await patch_trip(
        client, ws, sid, late, {"status": "cancelled", "notes": "No truck"}
    )
    assert cancelled.status_code == 200

    r = await client.get(f"{URL}/{sid}/trips", headers=ws.headers())

    assert r.status_code == 200
    rows = r.json()
    assert [t["id"] for t in rows] == [
        early["id"],
        late["id"],
        undated_a["id"],
        undated_b["id"],
    ]
    assert rows[0]["container_ids"] == [cid]
    assert rows[1]["status"] == "cancelled"
    assert rows[2]["container_ids"] == []


async def test_ac2_unknown_shipment_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(f"{URL}/{uuid.uuid4()}/trips", headers=ws.headers())
    assert r.status_code == 404


async def test_ac3_transitions(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)
    started = clock.now()
    shipment_v = await shipment_version(client, ws, sid)

    r = await patch_trip(client, ws, sid, trip, {"status": "dispatched"})
    assert r.status_code == 200, r.text
    dispatched = r.json()
    assert dispatched["status"] == "dispatched"
    assert dispatched["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'
    assert dispatched["departed_at"] is not None
    assert dispatched["arrived_at"] is None
    assert datetime.fromisoformat(dispatched["departed_at"]) >= started
    assert await shipment_version(client, ws, sid) == shipment_v + 1

    r = await patch_trip(client, ws, sid, dispatched, {"status": "in_transit"})
    assert r.status_code == 200
    in_transit = r.json()
    assert in_transit["departed_at"] == dispatched["departed_at"]

    r = await patch_trip(client, ws, sid, in_transit, {"status": "planned"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "trip_transition_invalid"

    r = await patch_trip(client, ws, sid, in_transit, {"status": "delivered"})
    assert r.status_code == 200
    delivered = r.json()
    assert delivered["arrived_at"] is not None

    for target in ("in_transit", "planned", "cancelled"):
        r = await patch_trip(client, ws, sid, delivered, {"status": target})
        assert r.status_code == 409, target
        assert r.json()["details"]["code"] == "trip_transition_invalid"


async def test_ac3_explicit_times_win_and_cancel_is_final(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)
    left = iso(T0 - timedelta(hours=5))

    r = await patch_trip(client, ws, sid, trip, {"status": "dispatched", "departed_at": left})
    assert r.status_code == 200
    assert r.json()["departed_at"].startswith(left[:16])

    r = await patch_trip(client, ws, sid, r.json(), {"status": "cancelled", "notes": "Strike"})
    assert r.status_code == 200
    cancelled = r.json()
    assert cancelled["status"] == "cancelled"
    assert cancelled["notes"] == "Strike"

    r = await patch_trip(client, ws, sid, cancelled, {"status": "dispatched"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "trip_transition_invalid"


async def test_ac3_invalid_move_answers_before_a_stale_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)
    ok = await patch_trip(client, ws, sid, trip, {"status": "cancelled", "notes": "x"})
    assert ok.status_code == 200

    # Repeating the move with the old ETag gets the meaningful 409, not 412.
    r = await patch_trip(client, ws, sid, trip, {"status": "cancelled"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "trip_transition_invalid"


async def test_ac3_a_patch_that_changes_nothing_bumps_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)
    before = await shipment_version(client, ws, sid)

    r = await patch_trip(client, ws, sid, trip, {"vehicle_number": trip["vehicle_number"]})

    assert r.status_code == 200
    assert r.json()["version"] == 1
    assert await shipment_version(client, ws, sid) == before


async def test_patch_changes_fields_and_containers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    c1 = await make_container(client, ws, sid)
    c2 = await make_container(client, ws, sid)
    trip = await post_trip(client, ws, sid, container_ids=[c1])

    r = await patch_trip(
        client,
        ws,
        sid,
        trip,
        {"driver_name": "Synthetic Driver", "container_ids": [c2], "to_place": "Gate 4"},
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["driver_name"] == "Synthetic Driver"
    assert body["to_place"] == "Gate 4"
    assert body["container_ids"] == [c2]
    assert body["version"] == 2

    r = await patch_trip(client, ws, sid, body, {"to_place": None})
    assert r.status_code == 422


async def test_ac4_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    other = (await make_shipment(client, ws))["id"]
    foreign = await make_container(client, ws, other)

    r = await client.post(
        f"{URL}/{sid}/trips", json=trip_body(container_ids=[foreign]), headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_container_foreign"

    r = await client.post(
        f"{URL}/{sid}/trips",
        json=trip_body(container_ids=[str(uuid.uuid4())]),
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_container_foreign"

    r = await client.post(
        f"{URL}/{sid}/trips", json=trip_body(transporter_name=None), headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_transporter_missing"

    customer = await make_party(client, ws, name="Synthetic Buyer", roles=["customer"])
    r = await client.post(
        f"{URL}/{sid}/trips",
        json=trip_body(transporter_party_id=customer),
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_transporter_invalid"

    r = await client.post(
        f"{URL}/{sid}/trips",
        json=trip_body(transporter_party_id=str(uuid.uuid4())),
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_transporter_invalid"

    forwarder = await make_party(
        client, ws, name="Synthetic Forwarding", roles=["freight_forwarder"]
    )
    ok = await client.post(
        f"{URL}/{sid}/trips",
        json=trip_body(transporter_party_id=forwarder),
        headers=ws.headers(),
    )
    assert ok.status_code == 201
    assert ok.json()["transporter_name"] == "Synthetic Forwarding"
    assert (await client.get(f"{URL}/{sid}/trips", headers=ws.headers())).json().__len__() == 1


async def test_ac4_a_patch_cannot_leave_the_trip_without_a_transporter(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)

    r = await patch_trip(client, ws, sid, trip, {"transporter_name": None})
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_transporter_missing"

    customer = await make_party(client, ws, name="Synthetic Buyer", roles=["customer"])
    r = await patch_trip(client, ws, sid, trip, {"transporter_party_id": customer})
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_transporter_invalid"


async def test_ac5_if_match_and_idempotency(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)

    r = await client.patch(
        f"{URL}/{sid}/trips/{trip['id']}", json={"notes": "x"}, headers=ws.headers()
    )
    assert r.status_code == 428

    ok = await patch_trip(client, ws, sid, trip, {"notes": "first"})
    assert ok.status_code == 200
    stale = await patch_trip(client, ws, sid, trip, {"notes": "second"})
    assert stale.status_code == 412

    headers = {**ws.headers(), "Idempotency-Key": f"trip-{uuid.uuid4()}"}
    body = trip_body(vehicle_number="XX-99-ZZ-0001")
    first = await client.post(f"{URL}/{sid}/trips", json=body, headers=headers)
    again = await client.post(f"{URL}/{sid}/trips", json=body, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.json()["id"] == first.json()["id"]
    assert again.headers["ETag"] == first.headers["ETag"]
    rows = (await client.get(f"{URL}/{sid}/trips", headers=ws.headers())).json()
    assert [t["vehicle_number"] for t in rows].count("XX-99-ZZ-0001") == 1


async def test_ac6_other_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)

    assert (await client.get(f"{URL}/{sid}/trips", headers=other_ws.headers())).status_code == 404
    assert (
        await client.post(f"{URL}/{sid}/trips", json=trip_body(), headers=other_ws.headers())
    ).status_code == 404
    r = await client.patch(
        f"{URL}/{sid}/trips/{trip['id']}",
        json={"notes": "x"},
        headers={**other_ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404

    mine = await make_shipment(client, other_ws)
    r = await client.patch(
        f"{URL}/{mine['id']}/trips/{trip['id']}",
        json={"notes": "x"},
        headers={**other_ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404
    # The trip is untouched.
    assert (await client.get(f"{URL}/{sid}/trips", headers=ws.headers())).json()[0]["notes"] is None


async def test_trip_of_another_shipment_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    other = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)

    r = await patch_trip(client, ws, other, trip, {"notes": "x"})

    assert r.status_code == 404


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)
    viewer = await ws.add_member(Role.VIEWER)

    r = await client.get(f"{URL}/{sid}/trips", headers=viewer)
    assert r.status_code == 200
    assert len(r.json()) == 1
    r = await client.post(f"{URL}/{sid}/trips", json=trip_body(), headers=viewer)
    assert r.status_code == 403
    r = await client.patch(
        f"{URL}/{sid}/trips/{trip['id']}",
        json={"notes": "x"},
        headers={**viewer, "If-Match": 'W/"1"'},
    )
    assert r.status_code == 403


async def test_a_closed_shipment_takes_no_more_trips(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    cancelled = await transition(client, ws, sid, "shipment", "cancelled", reason="Buyer withdrew")
    assert cancelled.status_code in (200, 201), cancelled.text

    r = await client.post(f"{URL}/{sid}/trips", json=trip_body(), headers=ws.headers())

    assert r.status_code == 409
    assert r.json()["details"]["code"] == "shipment_closed"


async def test_ac3_a_delivered_trip_takes_non_status_edits(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)
    r = await patch_trip(client, ws, sid, trip, {"status": "delivered"})
    assert r.status_code == 200
    delivered = r.json()
    assert delivered["departed_at"] is not None
    assert delivered["arrived_at"] is not None

    fixed = iso(T0 + timedelta(days=1))
    r = await patch_trip(
        client, ws, sid, delivered, {"arrived_at": fixed, "notes": "Gate time corrected"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["arrived_at"].startswith(fixed[:16])
    assert r.json()["status"] == "delivered"

    r = await patch_trip(client, ws, sid, r.json(), {"status": "delivered"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "trip_transition_invalid"


async def test_ac3_cancelling_needs_a_reason(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    trip = await post_trip(client, ws, sid)

    r = await patch_trip(client, ws, sid, trip, {"status": "cancelled"})
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_cancel_reason_missing"

    r = await patch_trip(client, ws, sid, trip, {"status": "cancelled", "notes": "Strike"})
    assert r.status_code == 200


async def test_ac4_blank_name_and_backwards_times(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    r = await client.post(
        f"{URL}/{sid}/trips", json=trip_body(transporter_name=""), headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_transporter_missing"

    trip = await post_trip(client, ws, sid)
    r = await patch_trip(
        client,
        ws,
        sid,
        trip,
        {
            "status": "delivered",
            "departed_at": iso(T0),
            "arrived_at": iso(T0 - timedelta(hours=1)),
        },
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "trip_times_invalid"
