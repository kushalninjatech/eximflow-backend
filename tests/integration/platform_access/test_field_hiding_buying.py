"""Field hiding on the buying, money and sampling paths other P1 modules added (ADR 0145): import
purchase orders' expected duty, supplier bills, lots and goods receipts, payments to suppliers and
sample costs all follow the caller's custom role, per class."""

from __future__ import annotations

from typing import Any

import httpx

from tests.integration.buying.support import (
    BILLS,
    GRN,
    LOTS,
    PO,
    import_po,
    masters,
    opening_lot,
    po_line,
    receipt_line,
    receive,
)
from tests.integration.conftest import Workspace
from tests.integration.money.support import OUTGOING, outgoing
from tests.integration.orders_support import master
from tests.integration.platform_access.support import (
    create_role,
    member_with_role,
    ok,
    problem,
)

PERMISSIONS = [
    "tenant:read",
    "master:read",
    "trade:read",
    "trade:write",
    "finance:read",
    "documents:write",
]


async def _hiding(client: httpx.AsyncClient, ws: Workspace, *classes: str) -> dict[str, str]:
    role = await create_role(
        client,
        ws,
        {
            "name": f"Buyer hiding {'+'.join(classes)}",
            "permissions": PERMISSIONS,
            "hidden_fields": [{"field_class": c} for c in classes],
        },
    )
    return await member_with_role(client, ws, role)


async def test_purchase_order_duty_lots_and_receipts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await masters(client, ws)
    po = await import_po(
        client,
        ws,
        m,
        [po_line(m.sorbitol)],
        expected_duty_amount="1200.00",
        expected_duty_currency="INR",
        expected_duty_note="BCD 7.5% + IGST",
    )
    no_cost = await _hiding(client, ws, "cost")
    no_supplier = await _hiding(client, ws, "supplier")
    seen = await ok(await client.get(f"{PO}/{po['id']}", headers=ws.headers()))
    assert seen["expected_duty_amount"] is not None
    blind = await ok(await client.get(f"{PO}/{po['id']}", headers=no_cost))
    assert blind["expected_duty_amount"] is None
    assert blind["expected_duty_note"] is None
    assert blind["supplier_name"] is not None

    receipt = await receive(client, ws, po, [receipt_line(po["lines"][0]["id"], "1000")])
    got = await ok(await client.get(f"{GRN}/{receipt['id']}", headers=no_supplier))
    assert (got["supplier_id"], got["supplier_name"]) == (None, None)
    assert (await ok(await client.get(f"{GRN}/{receipt['id']}", headers=no_cost)))[
        "supplier_id"
    ] == m.supplier

    lot = await opening_lot(
        client, ws, m.sorbitol, "200", unit_cost="2.4000", cost_currency="USD",
        supplier_id=m.local_supplier,
    )  # fmt: skip
    for headers, cost, supplier in (
        (ws.headers(), True, True),
        (no_cost, False, True),
        (no_supplier, True, False),
    ):
        read: dict[str, Any] = await ok(await client.get(f"{LOTS}/{lot['id']}", headers=headers))
        assert (read["unit_cost"] is not None) is cost
        assert (read["supplier_id"] is not None) is supplier
        listed = await ok(await client.get(LOTS, headers=headers))
        row = next(i for i in listed["items"] if i["id"] == lot["id"])
        assert (row["unit_cost"] is not None, row["supplier_name"] is not None) == (
            cost,
            supplier,
        )


async def test_supplier_bills_and_payments_out_need_costs_and_suppliers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await masters(client, ws)
    await outgoing(client, ws, m.supplier, "500.00")
    assert (await client.get(BILLS, headers=ws.headers())).status_code == 200
    assert (await client.get(OUTGOING, headers=ws.headers())).status_code == 200
    for hidden in ("cost", "supplier"):
        who = await _hiding(client, ws, hidden)
        problem(await client.get(BILLS, headers=who), 403, "costs_hidden")
        problem(await client.get(OUTGOING, headers=who), 403, "costs_hidden")
    margin_only = await _hiding(client, ws, "margin")
    assert (await client.get(BILLS, headers=margin_only)).status_code == 200
    assert (await client.get(OUTGOING, headers=margin_only)).status_code == 200


async def test_sample_costs_follow_the_policy(client: httpx.AsyncClient, ws: Workspace) -> None:
    mm = await master(client, ws)
    body = {
        "customer_id": mm.customer,
        "purpose": "Pre-order quality approval",
        "ship_to": "Rhein Chemie Synthetic, Werkstrasse 1, Hamburg",
        "lines": [
            {
                "product_id": mm.acetone,
                "description": "Acetone 99.5% sample",
                "quantity": "2",
                "unit": "KGM",
            }
        ],
        "cost_currency": "INR",
        "goods_cost": "450.00",
    }
    sample = await ok(await client.post("/api/v1/samples", json=body, headers=ws.headers()), 201)
    url = f"/api/v1/samples/{sample['id']}"
    assert (await ok(await client.get(url, headers=ws.headers())))["goods_cost"] == "450.0000"
    no_cost = await _hiding(client, ws, "cost")
    blind = await ok(await client.get(url, headers=no_cost))
    assert (blind["goods_cost"], blind["total_cost"], blind["costs_visible"]) == (
        None,
        None,
        False,
    )
    no_margin = await _hiding(client, ws, "margin")
    assert (await ok(await client.get(url, headers=no_margin)))["goods_cost"] == "450.0000"
