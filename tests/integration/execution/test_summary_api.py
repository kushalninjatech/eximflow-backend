"""The shipment summary (SHP-03, SHP-03a; ADR 0090): tracks, documents progress, money for
finance:read only, regulatory, next deadlines."""

from __future__ import annotations

from datetime import datetime

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import URL, booked, call, container
from tests.integration.payments.support import customer, invoice, sales_order

SO = "/api/v1/orders/sales-orders"


async def test_summary_of_a_booked_shipment(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    await container(client, ws, sid, "CSQU3054383")
    r = await client.get(f"{URL}/{sid}/summary", headers=ws.headers())
    assert r.status_code == 200, r.text
    s = r.json()
    assert r.headers["etag"] == f'W/"{s["version"]}"'
    assert s["ref"] == w["shipment"]["ref"]
    assert s["tracks"]["ops"]["state"] == "booked"
    assert s["phase"] == "pre_shipment"
    assert s["vessel_name"] == "SYNTHETIC STAR"
    assert s["booking_number"] == "BKG-SYN-1"
    assert s["pol"] == "INNSA"
    assert s["rollovers"] == 0
    docs = s["documents"]
    assert docs["required"] > 0
    assert docs["missing"] == docs["required"]
    assert docs["percent_complete"] == 0
    assert docs["containers"] == 1
    assert docs["containers_with_vgm"] == 0
    assert docs["packing_list_status"] is None
    kinds = [d["kind"] for d in s["next_deadlines"]]
    assert kinds.count("cutoff") == 3
    assert "sailing" in kinds
    assert "arrival" in kinds
    times = [datetime.fromisoformat(d["at"]) for d in s["next_deadlines"]]
    assert times == sorted(times)
    assert s["money"]["visible"] is True
    assert s["money"]["cargo_value"] == [{"currency": "USD", "amount": "45000.5000"}]
    assert s["regulatory"]["clearance_recorded"] is False
    # A waiver moves the percentage.
    code = s["documents"]["outstanding_mandatory"][0]
    await call(
        client, ws, "POST", f"{URL}/{sid}/requirements/{code}/waive", {"reason": "Synthetic"}
    )
    after = await call(client, ws, "GET", f"{URL}/{sid}/summary")
    assert after["documents"]["waived"] == 1
    assert after["documents"]["percent_complete"] == 100 // after["documents"]["required"]


async def test_money_only_for_finance_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, qty="2000", payment_method="open_account")
    shipment = await call(
        client,
        ws,
        "POST",
        f"{SO}/{so['id']}/shipments",
        {"pol": "INNSA", "pod": "DEHAM"},
        code=201,
    )
    sid = shipment["id"]
    await invoice(
        client,
        ws,
        so["id"],
        shipment_id=sid,
        amount="12450.00",
        issue_date="2026-10-01",
        due_date="2026-11-01",
    )
    # A draft isn't invoiced yet (ADR 0102): it doesn't count.
    await invoice(client, ws, so["id"], shipment_id=sid, draft=True, amount="100.00")
    owner = await call(client, ws, "GET", f"{URL}/{sid}/summary")
    money = owner["money"]
    assert money["invoices"] == 1
    assert money["invoiced"] == [{"currency": "USD", "amount": "12450.0000"}]
    assert money["outstanding"] == [{"currency": "USD", "amount": "12450.0000"}]
    assert money["settled"] == [{"currency": "USD", "amount": "0.0000"}]
    assert money["overdue_invoices"] == 1
    assert any(d["kind"] == "invoice_due" and d["overdue"] for d in owner["next_deadlines"])
    assert owner["tracks"]["money"]["state"] == "invoiced"
    ops = await ws.add_member(Role.OPERATIONS)
    seen = await call(client, ws, "GET", f"{URL}/{sid}/summary", headers=ops)
    assert seen["money"]["visible"] is False
    assert seen["money"]["invoiced"] == []
    assert seen["money"]["cargo_value"] == []
    assert seen["money"]["invoices"] == 1
    assert not any(d["kind"] == "invoice_due" for d in seen["next_deadlines"])
    finance = await ws.add_member(Role.FINANCE)
    assert (await call(client, ws, "GET", f"{URL}/{sid}/summary", headers=finance))["money"][
        "visible"
    ] is True


async def test_summary_guards(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await booked(client, ws)
    assert (
        await client.get(f"{URL}/{w['id']}/summary", headers=other_ws.headers())
    ).status_code == 404
    missing = f"{URL}/01936f1e-0000-7000-8000-000000000000/summary"
    assert (await client.get(missing, headers=ws.headers())).status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{URL}/{w['id']}/summary", headers=viewer)).status_code == 200
