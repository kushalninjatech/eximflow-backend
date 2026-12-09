"""Seed module `buying_stock` (#269): buying and stock data through the API, resumable."""

from __future__ import annotations

from typing import Any

from app.seed.demo import DemoReport, DemoWorld
from app.seed.modules.buying_stock import BuyingStockModule
from app.seed.modules.runner import SKIPPED, run_modules
from app.seed.modules.workspaces import resolve_workspaces


async def _items(world: DemoWorld, org: str, prefix: str, url: str, **q: Any) -> list[Any]:
    api = world.client(org, prefix)
    try:
        return list((await api.get(url, limit=200, **q))["items"])
    finally:
        await api.http.aclose()


async def test_buying_stock_seeds_both_workspaces_and_reruns_clean(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    workspaces = await resolve_workspaces(demo_world.sessions)
    first = await run_modules(demo_world, workspaces, modules=[BuyingStockModule])
    again = await run_modules(demo_world, workspaces, modules=[BuyingStockModule])
    assert again["buying_stock"] == {"meridian": SKIPPED, "nordhafen": SKIPPED}
    assert set(first["buying_stock"]) == {"meridian", "nordhafen"}

    by_key = {w.key: w for w in workspaces}
    m = by_key["meridian"]
    pos = [
        p
        for p in await _items(demo_world, m.org, m.prefix, "orders/purchase-orders")
        if "seed:buying_stock" in (p["notes"] or "")
    ]
    assert {p["status"] for p in pos} == {"issued", "acknowledged", "dispatched"}
    assert all(p["sales_order_id"] for p in pos)
    ack = next(p for p in pos if p["status"] == "acknowledged")
    assert ack["cargo_ready_date"]
    receipts = await _items(demo_world, m.org, m.prefix, "goods-receipts")
    assert len([r for r in receipts if r["delivery_reference"].startswith("SYN-DN-")]) >= 2
    lots = await _items(demo_world, m.org, m.prefix, "lots")
    assert len(lots) >= 3
    assert any(lot["source"] == "opening" for lot in lots)
    assert any(lot["expiry_state"] == "expiring" for lot in lots)
    inspections = await _items(demo_world, m.org, m.prefix, "inspections")
    seeded = [i for i in inspections if (i["batch_number"] or "").startswith("BN-SYN-")]
    assert {(i["outcome"], i["disposition"]) for i in seeded} == {
        ("pass", "accepted"),
        ("fail", "accepted"),
    }
    assert all(i["lot_id"] for i in seeded)
    bills = [
        b
        for b in await _items(demo_world, m.org, m.prefix, "vendor-bills")
        if b["supplier_bill_number"].startswith("SYN-INV-")
    ]
    assert {b["match_status"] for b in bills} == {"matched", "mismatch"}
    payments = await _items(demo_world, m.org, m.prefix, "outgoing-payments", kind="advance")
    assert any(
        p["bank_reference"] == "SYN-ADV-0001" and p["status"] == "recorded" for p in payments
    )

    n = by_key["nordhafen"]
    n_pos = [
        p
        for p in await _items(demo_world, n.org, n.prefix, "orders/purchase-orders")
        if "seed:buying_stock" in (p["notes"] or "")
    ]
    assert len(n_pos) == 2
    n_bills = await _items(demo_world, n.org, n.prefix, "vendor-bills")
    assert any(b["supplier_bill_number"].startswith("SYN-IMP-INV-") for b in n_bills)
