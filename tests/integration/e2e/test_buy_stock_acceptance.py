"""P1 buy-stock acceptance (Build Map rows 68-72, ADRs 0139-0141), AI off, every step by hand
through the API:

import purchase order from a foreign supplier (licences and permits from the rule packs, a manual
duty estimate) -> partial goods receipt counted in bags with a rejection -> a lot with batch and
expiry dates -> FEFO suggestion and allocation to a sales order -> a supplier bill matched 3-way
within the price tolerance and approved as a payable -> a second bill flagged (billed more than was
accepted) that can't be approved without a reason. No model is called.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.db.session import tenant_session
from tests.integration.buying.support import (
    API,
    BILLS,
    FEFO_URL,
    GRN,
    LOTS,
    NOW,
    PO,
    SETTINGS,
    STOCK,
    TODAY,
    ctx,
    if_match,
    masters,
    ok,
    po_line,
    post,
    problem,
    sales_order,
    warehouse,
)
from tests.integration.conftest import Workspace


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_import_to_payable_by_hand_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()

    # ---- AI off for the workspace (ADR 0080): every step below is a manual path.
    off = ok(await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=h))
    assert off["enabled"] is False
    assert all(f["enabled"] is False for f in off["features"])

    # ---- masters: a supplier in China, a buyer in the Netherlands, a product sold in kg
    m = await masters(client, ws)

    # ---- 1. import purchase order (row 68)
    po = await post(
        client,
        PO,
        {
            "supplier_id": m.supplier,
            "trade_direction": "import",
            "currency": "USD",
            "incoterm": "FOB",
            "incoterm_place": "Ningbo",
            "port_of_loading": "CNNGB",
            "port_of_discharge": "INNSA",
            "transport_mode": "sea",
            "expected_duty_amount": "28900.00",
            "expected_duty_currency": "INR",
            "expected_duty_note": "Broker's estimate before the bill of entry",
            "lines": [po_line(m.sorbitol, "1000", "2.5000")],
        },
        h,
    )
    assert (po["origin_country"], po["destination_country"]) == ("CN", "IN")
    assert po["expected_duty_source"] == "manual"
    assert po["total_amount"] == "2500.0000"
    po = ok(await client.post(f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=h))
    needs = ok(await client.get(f"{PO}/{po['id']}/requirements", headers=h))
    assert "IMPORT_DECL" in {d["document_type_code"] for d in needs["documents"]}
    assert "BILL_OF_ENTRY" in {d["code"] for d in needs["declarations"]}
    po_line_id = po["lines"][0]["id"]

    # ---- 2. partial goods receipt with a rejection, counted in 25 kg bags (row 69)
    receipt = await post(
        client,
        GRN,
        {
            "purchase_order_id": po["id"],
            "destination": "warehouse",
            "location_id": await warehouse(client, ws),
            "location_label": "Bay 4, rack B",
            "delivery_reference": "BL-NGB-26-0042",
            "lines": [
                {
                    "purchase_order_line_id": po_line_id,
                    "unit": "XBG",
                    "received_qty": "26",
                    "accepted_qty": "24",
                    "rejected_qty": "2",
                    "rejection_reason": "Two bags torn in transit",
                    "lot": {
                        "batch_number": "NB-SOR-2611",
                        "manufactured_on": (TODAY - timedelta(days=30)).isoformat(),
                        "expires_on": (TODAY + timedelta(days=330)).isoformat(),
                    },
                }
            ],
        },
        h,
    )
    [rl] = receipt["lines"]
    assert (rl["po_received_qty"], rl["po_accepted_qty"], rl["po_rejected_qty"]) == (
        "650.0000",
        "600.0000",
        "50.0000",
    )
    after = ok(await client.get(f"{PO}/{po['id']}", headers=h))
    assert after["receipt_status"] == "partially_received"
    assert after["lines"][0]["balance_qty"] == "400.0000"

    # ---- 3. the lot, with its batch and expiry (row 70)
    lot = ok(await client.get(f"{LOTS}/{rl['lot_id']}", headers=h))
    assert (lot["batch_number"], lot["on_hand_qty"], lot["unit"]) == (
        "NB-SOR-2611",
        "600.0000",
        "KGM",
    )
    assert (lot["origin_country"], lot["expiry_state"], lot["goods_receipt_ref"]) == (
        "CN",
        "ok",
        receipt["ref"],
    )
    stock = ok(await client.get(STOCK, params={"product_id": m.sorbitol}, headers=h))["items"]
    assert [(s["on_hand"], s["available"]) for s in stock] == [("600.0000", "600.0000")]

    # ---- 4. FEFO suggestion and allocation to a sales order
    so = await sales_order(client, ws, m, m.sorbitol, "500")
    suggestion = ok(
        await client.get(
            FEFO_URL,
            params={
                "product_id": m.sorbitol,
                "quantity": "500",
                "min_expiry": (TODAY + timedelta(days=180)).isoformat(),
            },
            headers=h,
        )
    )
    assert [(x["lot_id"], x["take"]) for x in suggestion["lots"]] == [(lot["id"], "500.0000")]
    allocated = await post(
        client,
        f"{LOTS}/{lot['id']}/allocations",
        {"sales_order_line_id": so["lines"][0]["id"], "quantity": "500"},
        if_match(h, lot["version"]),
    )
    assert (allocated["allocated_qty"], allocated["available_qty"]) == ("500.0000", "100.0000")
    stock = ok(await client.get(STOCK, params={"product_id": m.sorbitol}, headers=h))["items"]
    assert [(s["allocated"], s["available"]) for s in stock] == [("500.0000", "100.0000")]

    # ---- 5. supplier bill matched 3-way within the price tolerance, approved (row 72)
    current = ok(await client.get(SETTINGS, headers=h))
    ok(
        await client.put(
            SETTINGS,
            json={
                **{k: v for k, v in current.items() if k != "version"},
                "price_tolerance_pct": "1",
            },
            headers=if_match(h, current["version"]),
        )
    )
    first = await post(
        client,
        BILLS,
        {
            "purchase_order_id": po["id"],
            "supplier_bill_number": "NB-INV-26-311",
            "bill_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=60)).isoformat(),
            "stated_total_amount": "1506.00",
            "lines": [
                {"purchase_order_line_id": po_line_id, "quantity": "600", "unit_price": "2.5100"}
            ],
        },
        h,
    )
    assert (first["match_type"], first["match_status"]) == ("three_way", "within_tolerance")
    assert first["lines"][0]["issues"][0]["code"] == "price_over"
    approved = ok(
        await client.post(f"{BILLS}/{first['id']}/transitions", json={"to": "approved"}, headers=h)
    )
    assert (approved["status"], approved["outstanding_amount"], approved["due_date"]) == (
        "approved",
        "1506.0000",
        (TODAY + timedelta(days=60)).isoformat(),
    )

    # ---- 6. a second bill for goods not yet accepted is flagged
    second = await post(
        client,
        BILLS,
        {
            "purchase_order_id": po["id"],
            "supplier_bill_number": "NB-INV-26-312",
            "bill_date": TODAY.isoformat(),
            "lines": [
                {"purchase_order_line_id": po_line_id, "quantity": "400", "unit_price": "2.5000"}
            ],
        },
        h,
    )
    assert second["match_status"] == "mismatch"
    assert {i["code"] for i in second["lines"][0]["issues"]} == {"qty_over_received"}
    problem(
        await client.post(
            f"{BILLS}/{second['id']}/transitions", json={"to": "approved"}, headers=h
        ),
        409,
        "bill_mismatch",
    )
    payables = ok(await client.get(BILLS, params={"status": "approved"}, headers=h))["items"]
    assert [b["id"] for b in payables] == [first["id"]]

    # ---- the record of it all: events, history, and no model calls
    async with tenant_session(ctx(ws), ws.sessions) as s:
        types = set(
            (await s.execute(text("SELECT DISTINCT type FROM domain_events"))).scalars().all()
        )
        ai_runs = (await s.execute(text("SELECT count(*) FROM ai_runs"))).scalar_one()
    assert {
        "purchase_order.issued",
        "goods_receipt.posted",
        "purchase_order.goods_received",
        "lot.received",
        "lot.allocated",
        "vendor_bill.created",
        "vendor_bill.approved",
    } <= types
    assert ai_runs == 0
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "purchase_order", "subject_id": po["id"]},
            headers=h,
        )
    )
    assert any(receipt["ref"] in (e.get("summary") or "") for e in history["items"])
