"""Seed module `buying_stock` (#269): buying and stock data through the API, resumable."""

from __future__ import annotations

import random
from typing import Any

from app.core import clock
from app.seed.demo import DemoReport, DemoWorld
from app.seed.modules.base import DemoWorkspace, SeedContext
from app.seed.modules.buying_stock import BuyingStockModule
from app.seed.modules.refs import WorkspaceRefs
from app.seed.modules.runner import SKIPPED, run_modules
from app.seed.modules.workspaces import resolve_workspaces

SEEDED = "seed:buying_stock"


async def _get(world: DemoWorld, ws: DemoWorkspace, url: str, user: str = "owner", **q: Any) -> Any:
    api = world.client(ws.org, ws.prefix)
    try:
        return await api.get(url, user=user, **q)
    finally:
        await api.http.aclose()


async def _items(world: DemoWorld, ws: DemoWorkspace, url: str, **q: Any) -> list[Any]:
    return list((await _get(world, ws, url, limit=200, **q))["items"])


async def _snapshot(world: DemoWorld, ws: DemoWorkspace) -> dict[str, int]:
    urls = (
        "orders/purchase-orders",
        "goods-receipts",
        "lots",
        "inspections",
        "vendor-bills",
        "outgoing-payments",
        "generated-documents",
    )
    return {u: len(await _items(world, ws, u)) for u in urls}


async def _workspaces(world: DemoWorld) -> dict[str, DemoWorkspace]:
    return {w.key: w for w in await resolve_workspaces(world.sessions)}


async def test_buying_stock_seeds_both_workspaces_and_reruns_clean(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    by_key = await _workspaces(demo_world)
    workspaces = list(by_key.values())
    first = await run_modules(demo_world, workspaces, modules=[BuyingStockModule])
    again = await run_modules(demo_world, workspaces, modules=[BuyingStockModule])
    assert again["buying_stock"] == {
        "meridian": SKIPPED,
        "nordhafen": SKIPPED,
        "harbourline": SKIPPED,
        "lakeshore": SKIPPED,
    }
    assert set(first["buying_stock"]) == {"meridian", "nordhafen", "harbourline", "lakeshore"}

    m = by_key["meridian"]
    pos = [
        p
        for p in await _items(demo_world, m, "orders/purchase-orders")
        if SEEDED in (p["notes"] or "")
    ]
    assert len(pos) == 3
    assert {p["status"] for p in pos} == {"issued", "acknowledged", "dispatched"}
    assert all(p["sales_order_id"] for p in pos)
    ack = next(p for p in pos if p["status"] == "acknowledged")
    assert ack["cargo_ready_date"]
    received = next(p for p in pos if p["status"] == "dispatched")
    detail = await _get(demo_world, m, f"orders/purchase-orders/{received['id']}")
    assert detail["receipt_status"] == "received"

    receipts = [
        r
        for r in await _items(demo_world, m, "goods-receipts")
        if r["delivery_reference"].startswith("SYN-DN-0")
    ]
    assert len(receipts) == 2
    lots = await _items(demo_world, m, "lots")
    assert len(lots) >= 3
    assert any(lot["source"] == "opening" for lot in lots)
    assert any(lot["expiry_state"] == "expiring" for lot in lots)

    inspections = [
        i
        for i in await _items(demo_world, m, "inspections")
        if (i["batch_number"] or "").startswith("BN-SYN-")
    ]
    assert len(inspections) == 2
    assert {(i["outcome"], i["disposition"]) for i in inspections} == {
        ("pass", "accepted"),
        ("fail", "accepted"),
    }
    lot_ids = {lot["id"] for lot in lots}
    assert all(i["lot_id"] in lot_ids for i in inspections)
    passed = next(i for i in inspections if i["outcome"] == "pass")
    assert (await _get(demo_world, m, f"inspections/{passed['id']}"))["coa"] is not None

    bills = [
        b
        for b in await _items(demo_world, m, "vendor-bills")
        if b["supplier_bill_number"].startswith("SYN-INV-")
    ]
    assert {b["match_status"] for b in bills} == {"matched", "mismatch"}
    payments = await _items(demo_world, m, "outgoing-payments", kind="advance")
    assert [p["status"] for p in payments if p["bank_reference"] == "SYN-ADV-0001"] == ["recorded"]

    # Audited with the seeding users: the purchasing user created the orders.
    members = await _get(demo_world, m, "workspace/members")
    buyer = next(x["user_id"] for x in members if x["email"] == "arjun@meridian-exports.example")
    trail = (
        await _get(
            demo_world,
            m,
            "audit",
            subject_type="purchase_order",
            subject_id=pos[0]["id"],
            limit=50,
        )
    )["items"]
    assert trail
    assert any(e["action"] == "create" and e["actor_id"] == buyer for e in trail)

    n = by_key["nordhafen"]
    n_pos = [
        p
        for p in await _items(demo_world, n, "orders/purchase-orders")
        if SEEDED in (p["notes"] or "")
    ]
    assert len(n_pos) == 2
    n_receipts = [
        r
        for r in await _items(demo_world, n, "goods-receipts")
        if r["delivery_reference"].startswith("SYN-DN-IMP-")
    ]
    assert len(n_receipts) == 1
    n_lots = await _items(demo_world, n, "lots")
    assert any(lot["goods_receipt_id"] == n_receipts[0]["id"] for lot in n_lots)
    assert any(lot["source"] == "opening" for lot in n_lots)
    n_bills = [
        b
        for b in await _items(demo_world, n, "vendor-bills")
        if b["supplier_bill_number"].startswith("SYN-IMP-INV-")
    ]
    assert len(n_bills) == 1


async def test_rerun_without_the_marker_creates_nothing(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    by_key = await _workspaces(demo_world)
    for key in ("meridian", "nordhafen", "harbourline", "lakeshore"):
        ws = by_key[key]
        await run_modules(demo_world, [ws], modules=[BuyingStockModule])  # ensure it ran once
        before = await _snapshot(demo_world, ws)
        api = demo_world.client(ws.org, ws.prefix)
        try:
            ctx = SeedContext(
                world=demo_world,
                ws=ws,
                api=api,
                now=clock.now(),
                today=clock.now().date(),
                rng=random.Random("buying_stock"),
                refs=WorkspaceRefs(api),
            )
            created = await BuyingStockModule().run(ctx)
        finally:
            await api.http.aclose()
        assert created == 0
        assert await _snapshot(demo_world, ws) == before
