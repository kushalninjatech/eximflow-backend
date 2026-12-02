"""Buy-stock records inside legal entities (ADRs 0130, 0139-0141): goods receipts, lots and supplier
bills follow their purchase order's entity and are numbered in its series, receipts go to live
locations of that entity, and members limited to another entity can't open them."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.buying.support import (
    BILLS,
    GRN,
    LOTS,
    batch,
    import_po,
    masters,
    receipt_line,
    receive,
)
from tests.integration.conftest import Workspace
from tests.integration.masters.support import (
    API,
    ENTITIES,
    default_entity,
    dubai_entity,
    location,
    member_headers,
    ok,
    problem,
)


async def _series(
    client: httpx.AsyncClient, ws: Workspace, entity_id: str, key: str, template: str
) -> None:
    await ok(
        await client.put(
            f"{ENTITIES}/{entity_id}/numbering-series/{key}",
            json={"template": template},
            headers=ws.headers(),
        )
    )


async def _bill(
    client: httpx.AsyncClient, ws: Workspace, po: dict[str, Any], qty: str
) -> dict[str, Any]:
    body = {
        "purchase_order_id": po["id"],
        "supplier_bill_number": f"INV-{uuid.uuid4().hex[:6]}",
        "bill_date": "2026-12-01",
        "lines": [
            {
                "purchase_order_line_id": po["lines"][0]["id"],
                "quantity": qty,
                "unit_price": "2.5000",
            }
        ],
    }
    return await ok(await client.post(BILLS, json=body, headers=ws.headers()), 201)


async def test_an_import_po_receipt_lot_and_bill_of_an_entity_use_its_numbering(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await masters(client, ws)
    dubai = await dubai_entity(client, ws)
    for key, template in (
        ("purchase_order", "DXB-PO-{seq:4}"),
        ("goods_receipt", "DXB-GRN-{seq:3}"),
        ("lot", "DXB-LOT-{seq:4}"),
        ("vendor_bill", "DXB-VB-{seq:3}"),
    ):
        await _series(client, ws, dubai["id"], key, template)
    jebel_ali = await location(
        client, ws, code="DXB-JA", country="AE", city="Dubai", entity_id=dubai["id"]
    )
    po = await import_po(
        client,
        ws,
        m,
        entity_id=dubai["id"],
        expected_duty_amount="125.00",
        expected_duty_currency="USD",
    )
    # buy-stock's import fields and masters-ext's entity numbering on the same order.
    assert po["ref"] == "DXB-PO-0001"
    assert po["entity_id"] == dubai["id"]
    assert (po["trade_direction"], po["port_of_loading"], po["port_of_discharge"]) == (
        "import",
        "CNNGB",
        "INNSA",
    )
    assert po["expected_duty_source"] == "manual"
    receipt = await receive(
        client,
        ws,
        po,
        [receipt_line(po["lines"][0]["id"], "400", lot=batch("DXB-1", None))],
        location_id=jebel_ali["id"],
    )
    assert receipt["ref"] == "DXB-GRN-001"
    lot = await ok(
        await client.get(f"{LOTS}/{receipt['lines'][0]['lot_id']}", headers=ws.headers())
    )
    assert lot["ref"] == "DXB-LOT-0001"
    bill = await _bill(client, ws, po, "400")
    assert bill["ref"] == "DXB-VB-001"
    # The default entity keeps the workspace series.
    plain = await import_po(client, ws, m)
    assert plain["ref"].startswith("PO/")


async def test_a_receipt_goes_to_a_live_location_of_its_orders_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await masters(client, ws)
    dubai = await dubai_entity(client, ws)
    elsewhere = await location(
        client, ws, code="DXB-WH", country="AE", city="Dubai", entity_id=dubai["id"]
    )
    po = await import_po(client, ws, m)
    lines = [receipt_line(po["lines"][0]["id"], "10")]
    body = {
        "purchase_order_id": po["id"],
        "destination": "warehouse",
        "location_id": elsewhere["id"],
        "lines": lines,
    }
    problem(await client.post(GRN, json=body, headers=ws.headers()), 422, "location_invalid")
    body["location_id"] = str(uuid.uuid4())
    problem(await client.post(GRN, json=body, headers=ws.headers()), 422, "location_invalid")
    # Opening stock follows its location's entity.
    opening = await ok(
        await client.post(
            LOTS,
            json={
                "product_id": m.sorbitol,
                "quantity": "5",
                "location_id": elsewhere["id"],
                "reason": "Opening balance",
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert opening["location_id"] == elsewhere["id"]


async def test_entity_limited_members_cannot_open_another_entitys_receipts_lots_or_bills(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await masters(client, ws)
    po = await import_po(client, ws, m)
    receipt = await receive(
        client, ws, po, [receipt_line(po["lines"][0]["id"], "400", lot=batch("LIM-1", None))]
    )
    lot_id = receipt["lines"][0]["lot_id"]
    bill = await _bill(client, ws, po, "400")
    india = await default_entity(client, ws)
    dubai = await dubai_entity(client, ws)
    inside, inside_id = await member_headers(client, ws, Role.FINANCE)
    outside, outside_id = await member_headers(client, ws, Role.FINANCE)
    for member_id, entity in ((inside_id, india), (outside_id, dubai)):
        await ok(
            await client.put(
                f"{API}/workspace/members/{member_id}/entities",
                json={"entity_ids": [entity["id"]]},
                headers=ws.headers(),
            )
        )
    for url in (f"{GRN}/{receipt['id']}", f"{LOTS}/{lot_id}", f"{BILLS}/{bill['id']}"):
        assert (await client.get(url, headers=inside)).status_code == 200, url
        assert (await client.get(url, headers=outside)).status_code == 404, url
    listed = await ok(await client.get(LOTS, headers=outside))
    assert lot_id not in {x["id"] for x in listed["items"]}
