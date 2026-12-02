"""Branches, plants and warehouses (SET-05; ADR 0130 §6): CRUD with If-Match, idempotency and
archive, registrations per location validated by the location's pack, and locations on orders."""

from __future__ import annotations

import uuid

import httpx

from app.core.constants import Role
from tests.access_support import GSTIN
from tests.integration.conftest import Workspace
from tests.integration.masters.support import (
    API,
    LOCATIONS,
    SO,
    acetone,
    customer,
    dubai_entity,
    location,
    member_headers,
    ok,
    problem,
    sales_order,
    with_etag,
)
from tests.integration.orders_support import PO, line, party


async def test_create_get_list_and_edit_a_location(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    key = {"Idempotency-Key": f"loc-{uuid.uuid4()}"}
    body = {
        "code": "wh-vapi",
        "name": "Vapi warehouse",
        "kind": "warehouse",
        "line1": "Plot 7, GIDC",
        "city": "Vapi",
        "region": "Gujarat",
        "country": "in",
        "phone": "+912602400000",
    }
    r = await client.post(LOCATIONS, json=body, headers={**ws.headers(), **key})
    created = await ok(r, 201)
    assert created["code"] == "WH-VAPI"
    assert created["timezone"] == "UTC"  # the default entity's time zone (the workspace's)
    assert created["kind_label"] == "Warehouse"
    assert r.headers["ETag"] == 'W/"1"'
    replay = await ok(await client.post(LOCATIONS, json=body, headers={**ws.headers(), **key}), 201)
    assert replay["id"] == created["id"]
    problem(
        await client.post(LOCATIONS, json=body, headers=ws.headers()), 409, "location_code_taken"
    )
    plant = await location(client, ws, code="PL-1", kind="plant", timezone="Asia/Kolkata")
    rows = (await ok(await client.get(LOCATIONS, params={"kind": "plant"}, headers=ws.headers())))[
        "items"
    ]
    assert [x["id"] for x in rows] == [plant["id"]]
    found = (await ok(await client.get(LOCATIONS, params={"q": "vapi"}, headers=ws.headers())))[
        "items"
    ]
    assert created["id"] in {x["id"] for x in found}
    url = f"{LOCATIONS}/{created['id']}"
    assert (await client.patch(url, json={"name": "x"}, headers=ws.headers())).status_code == 428
    assert (
        await client.patch(url, json={"name": "x"}, headers=with_etag(ws.headers(), 5))
    ).status_code == 412
    edited = await ok(
        await client.patch(
            url, json={"name": "Vapi bonded warehouse"}, headers=with_etag(ws.headers(), 1)
        )
    )
    assert edited["name"] == "Vapi bonded warehouse"
    assert edited["version"] == 2
    problem(await client.patch(url, json={"city": None}, headers=with_etag(ws.headers(), 2)), 422)
    problem(
        await client.post(
            LOCATIONS, json={**body, "code": "TZ", "timezone": "Nowhere/Land"}, headers=ws.headers()
        ),
        422,
    )
    history = await ok(await client.get(f"{API}/audit", params={"limit": 50}, headers=ws.headers()))
    assert any(
        e["subject_type"] == "location" and e["subject_id"] == created["id"]
        for e in history["items"]
    )


async def test_location_registrations_follow_its_entity_and_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    wh = await location(client, ws, code="WH-GJ")
    reg = await ok(
        await client.post(
            f"{API}/registrations",
            json={"type_code": "GSTIN", "number": GSTIN, "location_id": wh["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    assert reg["country"] == "IN"
    assert reg["location_id"] == wh["id"]
    assert reg["entity_id"] == wh["entity_id"]
    bad = await client.post(
        f"{API}/registrations",
        json={"type_code": "GSTIN", "number": "27AAPFU0939F1Z0", "location_id": wh["id"]},
        headers=ws.headers(),
    )
    problem(bad, 422, "registration_invalid")
    detail = await ok(await client.get(f"{LOCATIONS}/{wh['id']}", headers=ws.headers()))
    assert [r["number"] for r in detail["registrations"]] == [GSTIN]
    listed = await ok(
        await client.get(
            f"{API}/registrations", params={"location_id": wh["id"]}, headers=ws.headers()
        )
    )
    assert [r["id"] for r in listed["items"]] == [reg["id"]]
    # Archiving is refused while the registration is live.
    body = problem(
        await client.delete(f"{LOCATIONS}/{wh['id']}", headers=with_etag(ws.headers(), 1)),
        409,
        "has_dependents",
    )
    assert body["details"]["dependents"][0]["subject_type"] == "company_registration"
    dxb = await dubai_entity(client, ws)
    problem(
        await client.post(
            f"{API}/registrations",
            json={
                "type_code": "GSTIN",
                "number": GSTIN,
                "location_id": wh["id"],
                "entity_id": dxb["id"],
            },
            headers=ws.headers(),
        ),
        422,
        "location_invalid",
    )


async def test_orders_reference_live_locations_of_their_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    plant = await location(client, ws, code="PL-A", kind="plant")
    dxb = await dubai_entity(client, ws)
    jebel = await location(
        client, ws, code="WH-JA", country="AE", city="Dubai", entity_id=dxb["id"]
    )
    assert jebel["timezone"] == "Asia/Dubai"
    buyer, acet = await customer(client, ws), await acetone(client, ws)
    so = await sales_order(
        client,
        ws,
        buyer,
        acet,
        ship_from_location_id=plant["id"],
        bill_from_location_id=plant["id"],
    )
    assert so["ship_from_location_id"] == plant["id"]
    body = {
        "customer_id": buyer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [line(acet)],
        "ship_from_location_id": jebel["id"],
    }
    problem(await client.post(SO, json=body, headers=ws.headers()), 422, "location_invalid")
    # A location used by an open order can't be archived.
    problem(
        await client.delete(f"{LOCATIONS}/{plant['id']}", headers=with_etag(ws.headers(), 1)),
        409,
        "has_dependents",
    )
    supplier = await party(client, ws, f"Synthetic Supplier {uuid.uuid4().hex[:5]}", ["supplier"])
    po_body = {
        "supplier_id": supplier,
        "currency": "AED",
        "entity_id": dxb["id"],
        "ship_to_location_id": jebel["id"],
        "lines": [line(acet, "10", "5.0000")],
    }
    po = await ok(await client.post(PO, json=po_body, headers=ws.headers()), 201)
    assert po["ship_to_location_id"] == jebel["id"]
    assert po["entity_id"] == dxb["id"]
    spare = await location(client, ws, code="WH-SPARE")
    r = await client.delete(f"{LOCATIONS}/{spare['id']}", headers=with_etag(ws.headers(), 1))
    assert r.status_code == 204
    archived = await ok(await client.get(f"{LOCATIONS}/{spare['id']}", headers=ws.headers()))
    assert archived["archived_at"] is not None
    problem(
        await client.patch(
            f"{LOCATIONS}/{spare['id']}", json={"name": "x"}, headers=with_etag(ws.headers(), 2)
        ),
        409,
        "subject_archived",
    )
    problem(
        await client.patch(
            f"{SO}/{so['id']}",
            json={"bill_from_location_id": spare["id"]},
            headers=with_etag(ws.headers(), so["version"]),
        ),
        422,
        "location_invalid",
    )


async def test_location_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    wh = await location(client, ws)
    sales, _ = await member_headers(client, ws, Role.SALES)
    assert (await client.get(f"{LOCATIONS}/{wh['id']}", headers=sales)).status_code == 200
    body = {"code": "X", "name": "x", "kind": "branch", "line1": "x", "city": "x", "country": "IN"}
    assert (await client.post(LOCATIONS, json=body, headers=sales)).status_code == 403
    assert (
        await client.get(f"{LOCATIONS}/{wh['id']}", headers=other_ws.headers())
    ).status_code == 404
    theirs = (await ok(await client.get(LOCATIONS, headers=other_ws.headers())))["items"]
    assert wh["id"] not in {x["id"] for x in theirs}
    assert (
        await client.get(LOCATIONS, params={"include_archived": True}, headers=sales)
    ).status_code == 403
