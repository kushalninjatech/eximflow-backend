"""One invoice, one number: the commercial invoice document (compose `CI`) and the invoice record
in receivables carry the same number whichever comes first. Before, each drew its own number from
the `invoice` series, so a shipment's CI said INV/26-27/0001 while the receivable, the reminders,
the realisation register and the e-BRC said INV/26-27/0002 (found by the core v1 acceptance test,
step 10)."""

from __future__ import annotations

from typing import Any

import httpx

from tests.integration.compose.support import GEN, World, post, world
from tests.integration.conftest import Workspace
from tests.integration.payments.support import live_lut

API = "/api/v1"


async def confirmed(client: httpx.AsyncClient, ws: Workspace, w: World) -> None:
    so = w.sales_order
    if so["status"] == "draft":
        await post(client, ws, f"{API}/orders/sales-orders/{so['id']}/issue-proforma", {}, 200)
    await post(
        client, ws, f"{API}/orders/sales-orders/{so['id']}/transitions", {"to": "confirmed"}, 200
    )


async def invoice(client: httpx.AsyncClient, ws: Workspace, w: World, **kw: Any) -> dict[str, Any]:
    body = {"sales_order_id": w.sales_order["id"], "shipment_id": w.shipment["id"], **kw}
    await live_lut(ws)  # an Indian seller issues under a live LUT (#60)
    return await post(client, ws, f"{API}/invoices", body)


async def generate_ci(client: httpx.AsyncClient, ws: Workspace, w: World) -> dict[str, Any]:
    return await post(client, ws, GEN, {"type": "CI", "shipment_id": w.shipment["id"]})


async def next_invoice_number(client: httpx.AsyncClient, ws: Workspace) -> str:
    r = await client.get(f"{API}/numbering-series/invoice/preview", headers=ws.headers())
    assert r.status_code == 200, r.text
    number: str = r.json()["next_number"]
    return number


async def test_an_invoice_raised_after_the_ci_document_carries_its_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await confirmed(client, ws, w)
    ci = await generate_ci(client, ws, w)
    following = await next_invoice_number(client, ws)
    inv = await invoice(client, ws, w)
    assert inv["ref"] == ci["doc_number"]
    # The series wasn't used a second time for the same invoice.
    assert await next_invoice_number(client, ws) == following


async def test_a_ci_document_drawn_up_after_the_invoice_prints_its_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await confirmed(client, ws, w)
    inv = await invoice(client, ws, w)
    ci = await generate_ci(client, ws, w)
    assert ci["doc_number"] == inv["ref"]


async def test_a_draft_finalised_after_the_ci_document_takes_its_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await confirmed(client, ws, w)
    draft = await invoice(client, ws, w, draft=True)
    assert draft["ref"] is None
    ci = await generate_ci(client, ws, w)
    r = await client.post(
        f"{API}/invoices/{draft['id']}/finalize",
        json={},
        headers={**ws.headers(), "If-Match": f'W/"{draft["version"]}"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ref"] == ci["doc_number"]


async def test_a_second_invoice_on_the_shipment_gets_a_number_of_its_own(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await confirmed(client, ws, w)
    ci = await generate_ci(client, ws, w)
    first = await invoice(client, ws, w, amount="5000.00")
    second = await invoice(client, ws, w, amount="1000.00")
    assert first["ref"] == ci["doc_number"]
    assert second["ref"] not in (None, ci["doc_number"])
    # Two invoices on the shipment: a new CI can't tell which one it prints, so it is numbered
    # as before (its current version keeps the number it has).
    again = await generate_ci(client, ws, w)
    assert again["doc_number"] == ci["doc_number"]


async def test_a_cancelled_invoice_number_is_never_reused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await confirmed(client, ws, w)
    ci = await generate_ci(client, ws, w)
    first = await invoice(client, ws, w)
    assert first["ref"] == ci["doc_number"]
    r = await client.post(
        f"{API}/invoices/{first['id']}/transitions",
        json={"to": "cancelled", "reason": "Raised on the wrong terms"},
        headers={**ws.headers(), "If-Match": f'W/"{first["version"]}"'},
    )
    assert r.status_code == 200, r.text
    again = await invoice(client, ws, w)
    assert again["ref"] not in (None, ci["doc_number"])
