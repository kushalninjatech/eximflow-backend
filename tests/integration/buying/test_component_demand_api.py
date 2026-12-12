"""Component demand from BOMs (#674, ADR 0731) over HTTP on the real database: explosion at
confirmation with scrap and need-by, open demand net of stock and open POs, one PO line serving
two orders, share rules, coverage, review flags that never touch POs, tenant isolation, entity
scope and permissions. Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.component_demand import ComponentDemand, PurchaseOrderLineDemand
from app.models.orders import PurchaseOrder, SalesOrder
from app.repositories.event_hooks import HookScope
from app.services.component_demand.compute import required_quantity
from app.services.component_demand.hooks import explode
from tests.integration.buying.support import API, PO, SO, ok, opening_lot, party, post, problem
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.asyncio

DEMAND = f"{API}/purchasing/demand"
DEMAND_PO = f"{DEMAND}/purchase-orders"
PRODUCTS = f"{API}/products"
ENTITIES = f"{API}/entities"


def procurement(so_id: str) -> str:
    return f"{SO}/{so_id}/procurement"


def review(demand_id: str) -> str:
    return f"{DEMAND}/{demand_id}/review"


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


# ---------------------------------------------------------------- builders


async def make_product(
    client: httpx.AsyncClient, ws: Workspace, prefix: str, name: str, unit: str
) -> dict[str, Any]:
    body = {
        "sku": f"{prefix}-{uuid.uuid4().hex[:6]}",
        "name": name,
        "category": "other",
        "unit": unit,
    }
    return dict(await post(client, PRODUCTS, body, ws.headers()))


@dataclass(frozen=True)
class World:
    supplier: str
    customer: str
    tote: dict[str, Any]
    canvas: dict[str, Any]
    rivet: dict[str, Any]
    traded: dict[str, Any]


async def supplier_of(
    client: httpx.AsyncClient,
    ws: Workspace,
    product_id: str,
    supplier_id: str,
    *,
    lead: int | None,
    preferred: bool = False,
) -> None:
    body: dict[str, Any] = {
        "supplier_id": supplier_id,
        "lead_time_days": lead,
        "approval_status": "approved",
        "preferred": preferred,
    }
    await post(client, f"{PRODUCTS}/{product_id}/suppliers", body, ws.headers())


async def world(client: httpx.AsyncClient, ws: Workspace) -> World:
    """A cotton tote (C62) made of 0.25 MTR canvas (5 % scrap) and 2 rivets; a traded product
    without a BOM. Rivets: a preferred supplier at 14 days and a quicker one at 7; canvas: two
    suppliers at 10 and 20 days, none preferred."""
    supplier = await party(client, ws, "Surat Trims Synthetic", ["supplier"], "IN")
    other = await party(client, ws, "Ahmedabad Mills Synthetic", ["supplier"], "IN")
    customer = await party(client, ws, "Hamburg Bags Synthetic GmbH", ["customer"], "DE")
    tote = await make_product(client, ws, "TOTE", "Cotton tote (synthetic)", "C62")
    canvas = await make_product(client, ws, "CANVAS", "Canvas 10 oz (synthetic)", "MTR")
    rivet = await make_product(client, ws, "RIVET", "Rivet (synthetic)", "C62")
    traded = await make_product(client, ws, "TRADED", "Jute bag (synthetic)", "C62")
    await supplier_of(client, ws, rivet["id"], supplier, lead=14, preferred=True)
    await supplier_of(client, ws, rivet["id"], other, lead=7)
    await supplier_of(client, ws, canvas["id"], supplier, lead=20)
    await supplier_of(client, ws, canvas["id"], other, lead=10)
    r = await client.put(
        f"{PRODUCTS}/{tote['id']}/bom",
        json={
            "lines": [
                {
                    "component_product_id": canvas["id"],
                    "quantity": "0.25",
                    "unit": "MTR",
                    "scrap_pct": "5",
                },
                {"component_product_id": rivet["id"], "quantity": "2", "unit": "C62"},
            ]
        },
        headers=ws.headers(),
    )
    ok(r)
    return World(supplier, customer, tote, canvas, rivet, traded)


def so_line(product: dict[str, Any], qty: str) -> dict[str, Any]:
    return {
        "product_id": product["id"],
        "description": product["name"],
        "quantity": qty,
        "unit": product["unit"],
        "unit_price": "4.5000",
    }


async def order(
    client: httpx.AsyncClient,
    ws: Workspace,
    w: World,
    lines: list[dict[str, Any]],
    *,
    ship: str | None = "2027-03-15",
    entity_id: str | None = None,
    confirm: bool = True,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": w.customer,
        "currency": "EUR",
        "incoterm": "FOB",
        "incoterm_place": "Mundra",
        "payment_method": "open_account",
        "latest_ship_date": ship,
        "lines": lines,
    }
    if entity_id is not None:
        body["entity_id"] = entity_id
    so = dict(await post(client, SO, body, ws.headers()))
    if confirm:
        so = ok(
            await client.post(
                f"{SO}/{so['id']}/transitions", json={"to": "confirmed"}, headers=ws.headers()
            )
        )
    return so


async def rows_of(client: httpx.AsyncClient, ws: Workspace, so_id: str) -> dict[str, Any]:
    """The order's demand rows by component SKU prefix (CANVAS, RIVET)."""
    body = ok(await client.get(procurement(so_id), headers=ws.headers()))
    return {r["unit"]: r for r in body["rows"]}


async def demand_rows(ws: Workspace, so_id: str) -> list[ComponentDemand]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(ComponentDemand).where(ComponentDemand.sales_order_id == uuid.UUID(so_id))
        return list((await s.execute(stmt)).scalars())


async def count(ws: Workspace, model: Any) -> int:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(model))).scalar_one())


async def events(ws: Workspace, kind: str, subject_id: str | None = None) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == kind)
        if subject_id is not None:
            stmt = stmt.where(DomainEvent.subject_id == uuid.UUID(subject_id))
        return list((await s.execute(stmt)).scalars())


def share(row: dict[str, Any], qty: str) -> dict[str, Any]:
    return {"component_demand_id": row["id"], "quantity": qty}


def po_body(w: World, lines: list[dict[str, Any]]) -> dict[str, Any]:
    return {"supplier_id": w.supplier, "currency": "INR", "lines": lines}


def rivet_line(w: World, qty: str, shares: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    return {
        "product_id": w.rivet["id"],
        "quantity": qty,
        "unit": kw.pop("unit", "C62"),
        "unit_price": "1.2000",
        "shares": shares,
        **kw,
    }


async def two_orders(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Order A: 100 totes, ship 15 Feb (rivets needed 1 Feb); order B: 150 totes, ship 15 Mar
    (rivets needed 1 Mar)."""
    a = await order(client, ws, w, [so_line(w.tote, "100")], ship="2027-02-15")
    b = await order(client, ws, w, [so_line(w.tote, "150")], ship="2027-03-15")
    return a, b


async def second_entity(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    entities = ok(await client.get(ENTITIES, headers=ws.headers()))["items"]
    default = next(e for e in entities if e["is_default"])["id"]
    other = await post(
        client,
        ENTITIES,
        {
            "code": "GUJ",
            "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
            "country": "IN",
            "base_currency": "INR",
            "timezone": "Asia/Kolkata",
        },
        ws.headers(),
    )
    return str(default), str(other["id"])


async def restricted(client: httpx.AsyncClient, ws: Workspace, entity_id: str) -> dict[str, str]:
    """A new admin limited to one entity."""
    headers = await ws.add_member(Role.ADMIN)
    me = ok(await client.get(f"{API}/me", headers=headers))
    members: Any = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in members if m["user_id"] == me["user_id"])
    limited = ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [entity_id]},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True
    return headers


# ---------------------------------------------------------------- AC1


async def test_confirming_explodes_one_level_with_scrap_and_need_by(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    so = await order(client, ws, w, [so_line(w.tote, "100"), so_line(w.traded, "40")])
    body = ok(await client.get(procurement(so["id"]), headers=ws.headers()))
    rows = {r["unit"]: r for r in body["rows"]}
    assert set(rows) == {"MTR", "C62"}  # the traded line has no BOM: no rows
    canvas, rivet = rows["MTR"], rows["C62"]
    tote_line = next(ln for ln in so["lines"] if ln["product_id"] == w.tote["id"])
    assert (canvas["required_qty"], canvas["need_by"]) == ("26.2500", "2027-03-05")
    assert (rivet["required_qty"], rivet["need_by"]) == ("200.0000", "2027-03-01")
    for r in (canvas, rivet):
        assert r["sales_order_id"] == so["id"]
        assert r["sales_order_ref"] == so["ref"]
        assert (r["sales_order_line_id"], r["line_no"]) == (tote_line["id"], 1)
        assert (r["product_id"], r["product_sku"]) == (w.tote["id"], w.tote["sku"])
        assert (r["bom_revision"], r["covered_qty"], r["needs_review"]) == (1, "0.0000", False)
        assert r["open_qty"] == r["required_qty"]
    assert (canvas["component_product_id"], canvas["component_sku"], canvas["component_name"]) == (
        w.canvas["id"],
        w.canvas["sku"],
        "Canvas 10 oz (synthetic)",
    )
    assert (rivet["component_product_id"], rivet["component_sku"], rivet["component_name"]) == (
        w.rivet["id"],
        w.rivet["sku"],
        "Rivet (synthetic)",
    )
    stored = {d.unit: d for d in await demand_rows(ws, so["id"])}
    assert str(stored["MTR"].quantity_per_unit) == "0.250000"
    assert str(stored["MTR"].scrap_pct) == "5.00"
    assert (str(stored["MTR"].order_qty), stored["MTR"].lead_time_days) == ("100.0000", 10)
    assert stored["C62"].lead_time_days == 14  # the preferred supplier, though slower
    assert stored["C62"].entity_id == stored["MTR"].entity_id

    # The hook running again (a replayed event) adds nothing.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(
            DomainEvent.type == "sales_order.confirmed",
            DomainEvent.subject_id == uuid.UUID(so["id"]),
        )
        event = (await s.execute(stmt)).scalar_one()
        await explode(HookScope(s), sys_ctx(ws), event)
    assert len(await demand_rows(ws, so["id"])) == 2

    # An order without a latest ship date: need-by is unknown.
    open_ended = await order(client, ws, w, [so_line(w.tote, "4")], ship=None)
    assert {r["need_by"] for r in (await rows_of(client, ws, open_ended["id"])).values()} == {None}
    # A draft order has no demand yet.
    draft = await order(client, ws, w, [so_line(w.tote, "4")], confirm=False)
    assert ok(await client.get(procurement(draft["id"]), headers=ws.headers()))["rows"] == []


async def test_procurement_names_components_of_a_closed_order(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    so = await order(client, ws, w, [so_line(w.tote, "10")])
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        await s.execute(
            update(SalesOrder).where(SalesOrder.id == uuid.UUID(so["id"])).values(status="closed")
        )
    # Closed orders drop out of the demand list, so procurement must name the components itself.
    page = ok(await client.get(DEMAND, params={"sales_order_id": so["id"]}, headers=ws.headers()))
    assert page["items"] == []
    body = ok(await client.get(procurement(so["id"]), headers=ws.headers()))
    named = {
        r["component_product_id"]: (r["component_sku"], r["component_name"]) for r in body["rows"]
    }
    assert named == {
        w.canvas["id"]: (w.canvas["sku"], "Canvas 10 oz (synthetic)"),
        w.rivet["id"]: (w.rivet["sku"], "Rivet (synthetic)"),
    }


# ---------------------------------------------------------------- AC2


async def test_open_demand_nets_stock_and_open_purchase_orders(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    a, b = await two_orders(client, ws, w)
    await opening_lot(client, ws, w.rivet["id"], "150")
    # A plain draft PO of 100 rivets, serving no demand.
    plain = {
        "supplier_id": w.supplier,
        "currency": "INR",
        "lines": [
            {
                "product_id": w.rivet["id"],
                "description": "Rivets",
                "quantity": "100",
                "unit": "C62",
                "unit_price": "1.0000",
            }
        ],
    }
    await post(client, PO, plain, ws.headers())

    page = ok(
        await client.get(
            DEMAND, params={"component_product_id": w.rivet["id"]}, headers=ws.headers()
        )
    )
    assert page["next_cursor"] is None
    [rivet] = page["items"]
    assert (rivet["component_sku"], rivet["component_name"], rivet["unit"]) == (
        w.rivet["sku"],
        "Rivet (synthetic)",
        "C62",
    )
    assert (rivet["available"], rivet["on_order"]) == ("150.0000", "100.0000")
    assert (rivet["open_qty"], rivet["suggested_qty"]) == ("500.0000", "250.0000")
    assert rivet["preferred_supplier_id"] == w.supplier
    ra, rb = rivet["rows"]
    for r in (ra, rb):  # AC2: each row names the component the group is for
        assert (r["component_product_id"], r["component_sku"], r["component_name"]) == (
            w.rivet["id"],
            w.rivet["sku"],
            "Rivet (synthetic)",
        )
    assert (ra["sales_order_id"], ra["need_by"], ra["open_qty"], ra["suggested_qty"]) == (
        a["id"],
        "2027-02-01",
        "200.0000",
        "0.0000",
    )
    assert (rb["sales_order_id"], rb["need_by"], rb["open_qty"], rb["suggested_qty"]) == (
        b["id"],
        "2027-03-01",
        "300.0000",
        "250.0000",
    )
    for row in (ra, rb):
        assert "unit_price" not in row

    # Every component, by SKU; one per page.
    first = ok(await client.get(DEMAND, params={"limit": 1}, headers=ws.headers()))
    assert [c["component_product_id"] for c in first["items"]] == [w.canvas["id"]]
    assert first["items"][0]["suggested_qty"] == "65.6250"  # 26.25 + 39.375 -> 39.3750
    second = ok(
        await client.get(
            DEMAND, params={"limit": 1, "cursor": first["next_cursor"]}, headers=ws.headers()
        )
    )
    assert [c["component_product_id"] for c in second["items"]] == [w.rivet["id"]]
    assert second["next_cursor"] is None
    # One order's rows only; the component's figures stay the component's.
    only_b = ok(await client.get(DEMAND, params={"sales_order_id": b["id"]}, headers=ws.headers()))
    rivet_b = next(c for c in only_b["items"] if c["component_product_id"] == w.rivet["id"])
    assert [r["sales_order_id"] for r in rivet_b["rows"]] == [b["id"]]
    assert rivet_b["suggested_qty"] == "250.0000"
    unknown = await client.get(
        DEMAND, params={"sales_order_id": str(uuid.uuid4())}, headers=ws.headers()
    )
    problem(unknown, 404)
    bad = await client.get(DEMAND, params={"cursor": "not-a-cursor"}, headers=ws.headers())
    problem(bad, 400)


# ---------------------------------------------------------------- AC3


async def test_one_line_serves_two_orders(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    a, b = await two_orders(client, ws, w)
    ra, rb = (
        (await rows_of(client, ws, a["id"]))["C62"],
        (await rows_of(client, ws, b["id"]))["C62"],
    )
    body = po_body(w, [rivet_line(w, "600", [share(ra, "200"), share(rb, "300")])])
    key = {**ws.headers(), "Idempotency-Key": f"demand-{uuid.uuid4().hex}"}
    result = await post(client, DEMAND_PO, body, key)
    po = result["purchase_order"]
    assert (po["status"], po["sales_order_id"], po["entity_id"]) == ("draft", None, a["entity_id"])
    [line] = po["lines"]
    assert (line["quantity"], line["unit"], line["description"]) == (
        "600.0000",
        "C62",
        "Rivet (synthetic)",
    )
    assert line["sales_order_line_id"] is None
    assert sorted((s["sales_order_id"], s["quantity"]) for s in result["shares"]) == sorted(
        [(a["id"], "200.0000"), (b["id"], "300.0000")]
    )
    assert {s["purchase_order_line_id"] for s in result["shares"]} == {line["id"]}

    covered = ok(
        await client.get(
            DEMAND,
            params={"component_product_id": w.rivet["id"], "include_covered": "true"},
            headers=ws.headers(),
        )
    )
    [rivet] = covered["items"]
    assert [(r["covered_qty"], r["open_qty"]) for r in rivet["rows"]] == [
        ("200.0000", "0.0000"),
        ("300.0000", "0.0000"),
    ]
    assert (rivet["on_order"], rivet["open_qty"], rivet["suggested_qty"]) == (
        "100.0000",
        "0.0000",
        "0.0000",
    )
    # Without covered rows the component is gone.
    open_only = ok(
        await client.get(
            DEMAND, params={"component_product_id": w.rivet["id"]}, headers=ws.headers()
        )
    )
    assert open_only["items"] == []

    linked = await events(ws, "purchase_order.demand_linked", po["id"])
    assert len(linked) == 1
    assert linked[0].payload["shares"] == 2
    assert sorted(linked[0].payload["sales_order_ids"]) == sorted([a["id"], b["id"]])
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        audits = list(
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.subject_id == uuid.UUID(po["id"]))
                )
            ).scalars()
        )
    assert {"create", "update"} <= set(audits)

    # The same Idempotency-Key replays: one purchase order, two shares.
    again = await post(client, DEMAND_PO, body, key)
    assert again["purchase_order"]["id"] == po["id"]
    assert await count(ws, PurchaseOrderLineDemand) == 2
    assert await count(ws, PurchaseOrder) == 1

    # Shares from one order set the PO's sales order.
    c = await order(client, ws, w, [so_line(w.tote, "10")])
    rc = (await rows_of(client, ws, c["id"]))["C62"]
    single = await post(
        client, DEMAND_PO, po_body(w, [rivet_line(w, "20", [share(rc, "20")])]), ws.headers()
    )
    assert single["purchase_order"]["sales_order_id"] == c["id"]


# ---------------------------------------------------------------- AC4

SHARE_CASES = (
    "share_exceeds_open",
    "shares_exceed_line",
    "share_product_mismatch",
    "demand_mixed_entities",
    "demand_repeated",
    "line_unit_not_component_unit",
    "demand_not_open",
    "demand_not_found",
)


@pytest.mark.parametrize("case", SHARE_CASES)
async def test_share_rules(client: httpx.AsyncClient, ws: Workspace, case: str) -> None:
    w = await world(client, ws)
    a, b = await two_orders(client, ws, w)
    rows_a, rows_b = await rows_of(client, ws, a["id"]), await rows_of(client, ws, b["id"])
    ra, rb = rows_a["C62"], rows_b["C62"]
    status, lines = 422, [rivet_line(w, "500", [share(ra, "200"), share(rb, "300")])]
    if case == "share_exceeds_open":
        status, lines = 409, [rivet_line(w, "500", [share(ra, "250")])]
    elif case == "shares_exceed_line":
        lines = [rivet_line(w, "100", [share(ra, "60"), share(rb, "60")])]
    elif case == "share_product_mismatch":
        lines = [
            {
                "product_id": w.canvas["id"],
                "quantity": "10",
                "unit": "MTR",
                "shares": [share(ra, "10")],
            }
        ]
    elif case == "demand_mixed_entities":
        _, other = await second_entity(client, ws)
        c = await order(client, ws, w, [so_line(w.tote, "10")], entity_id=other)
        rc = (await rows_of(client, ws, c["id"]))["C62"]
        lines = [rivet_line(w, "220", [share(ra, "200"), share(rc, "20")])]
    elif case == "demand_repeated":
        lines = [rivet_line(w, "100", [share(ra, "50")]), rivet_line(w, "100", [share(ra, "50")])]
    elif case == "line_unit_not_component_unit":
        lines = [rivet_line(w, "500", [share(ra, "200")], unit="KGM")]
    elif case == "demand_not_open":
        status = 409
        ok(
            await client.post(
                f"{SO}/{a['id']}/transitions",
                json={"to": "cancelled", "reason": "Buyer withdrew the order"},
                headers=ws.headers(),
            )
        )
    elif case == "demand_not_found":
        status = 404
        lines = [rivet_line(w, "10", [{"component_demand_id": str(uuid.uuid4()), "quantity": "1"}])]
    before = (await count(ws, PurchaseOrder), await count(ws, PurchaseOrderLineDemand))
    r = await client.post(DEMAND_PO, json=po_body(w, lines), headers=ws.headers())
    problem(r, status, case)
    assert (await count(ws, PurchaseOrder), await count(ws, PurchaseOrderLineDemand)) == before


async def test_share_cannot_over_cover_a_row(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    a, b = await two_orders(client, ws, w)
    ra = (await rows_of(client, ws, a["id"]))["C62"]
    # PO 1 covers row A in full; PO 2's one more rivet on A is refused.
    await post(
        client, DEMAND_PO, po_body(w, [rivet_line(w, "200", [share(ra, "200")])]), ws.headers()
    )
    r = await client.post(
        DEMAND_PO, json=po_body(w, [rivet_line(w, "1", [share(ra, "1")])]), headers=ws.headers()
    )
    problem(r, 409, "share_exceeds_open")
    assert await count(ws, PurchaseOrder) == 1

    # Two requests at once on row B (open 300), 200 each: at most one succeeds.
    rb = (await rows_of(client, ws, b["id"]))["C62"]
    body = po_body(w, [rivet_line(w, "200", [share(rb, "200")])])
    results = await asyncio.gather(
        client.post(DEMAND_PO, json=body, headers=ws.headers()),
        client.post(DEMAND_PO, json=body, headers=ws.headers()),
    )
    codes = sorted(res.status_code for res in results)
    assert codes == [201, 409], [res.text for res in results]
    refused = next(res for res in results if res.status_code == 409)
    problem(refused, 409, "share_exceeds_open")
    row = (await rows_of(client, ws, b["id"]))["C62"]
    assert row["covered_qty"] == "200.0000"
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        total = (
            await s.execute(
                select(func.sum(PurchaseOrderLineDemand.quantity)).where(
                    PurchaseOrderLineDemand.component_demand_id == uuid.UUID(rb["id"])
                )
            )
        ).scalar_one()
    assert total <= 300


async def test_converted_units_store_reproducible_quantities(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A BOM line in KGM for components kept in TNE: 0.5 KGM is 0.000500 TNE; 0.0004 KGM rounds
    up to 0.000001 TNE, never to 0. `required_qty` comes from the stored values."""
    w = await world(client, ws)
    bag = await make_product(client, ws, "BAG", "Woven bag (synthetic)", "C62")
    resin = await make_product(client, ws, "RESIN", "PP resin (synthetic)", "TNE")
    dye = await make_product(client, ws, "DYE", "Masterbatch (synthetic)", "TNE")
    r = await client.put(
        f"{PRODUCTS}/{bag['id']}/bom",
        json={
            "lines": [
                {"component_product_id": resin["id"], "quantity": "0.5", "unit": "KGM"},
                {
                    "component_product_id": dye["id"],
                    "quantity": "0.0004",
                    "unit": "KGM",
                    "scrap_pct": "2",
                },
            ]
        },
        headers=ws.headers(),
    )
    ok(r)
    so = await order(client, ws, w, [so_line(bag, "3")])
    stored = {d.component_product_id: d for d in await demand_rows(ws, so["id"])}
    resin_row, dye_row = stored[uuid.UUID(resin["id"])], stored[uuid.UUID(dye["id"])]
    assert (str(resin_row.quantity_per_unit), resin_row.unit) == ("0.000500", "TNE")
    assert str(resin_row.required_qty) == "0.0015"
    assert str(dye_row.quantity_per_unit) == "0.000001"
    assert str(dye_row.required_qty) == "0.0001"
    for row in (resin_row, dye_row):
        assert row.required_qty == required_quantity(
            row.quantity_per_unit, row.order_qty, row.scrap_pct
        )
        assert row.lead_time_days == 0  # no supplier: 0 is the lead time used
        assert row.need_by is not None


# ---------------------------------------------------------------- AC5


async def test_coverage_pct(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    so = await order(client, ws, w, [so_line(w.tote, "100")])
    rows = await rows_of(client, ws, so["id"])
    body = po_body(
        w,
        [
            {
                "product_id": w.canvas["id"],
                "quantity": "26.25",
                "unit": "MTR",
                "shares": [share(rows["MTR"], "26.25")],
            },
            rivet_line(w, "100", [share(rows["C62"], "100")]),
        ],
    )
    po = (await post(client, DEMAND_PO, body, ws.headers()))["purchase_order"]
    proc = ok(await client.get(procurement(so["id"]), headers=ws.headers()))
    assert proc["coverage_pct"] == "75.0"
    assert {r["unit"]: r["open_qty"] for r in proc["rows"]} == {"MTR": "0.0000", "C62": "100.0000"}
    # An order without BOM lines: no rows, no coverage.
    traded = await order(client, ws, w, [so_line(w.traded, "10")])
    empty = ok(await client.get(procurement(traded["id"]), headers=ws.headers()))
    assert (empty["coverage_pct"], empty["rows"]) == (None, [])
    problem(await client.get(procurement(str(uuid.uuid4())), headers=ws.headers()), 404)
    # A cancelled purchase order's shares stop counting: the demand is open again.
    ok(
        await client.post(
            f"{PO}/{po['id']}/transitions",
            json={"to": "cancelled", "reason": "Supplier can't deliver"},
            headers=ws.headers(),
        )
    )
    proc = ok(await client.get(procurement(so["id"]), headers=ws.headers()))
    assert proc["coverage_pct"] == "0.0"
    assert {r["unit"]: r["open_qty"] for r in proc["rows"]} == {
        "MTR": "26.2500",
        "C62": "200.0000",
    }


# ---------------------------------------------------------------- AC6


async def test_bom_change_flags_rows_and_leaves_purchase_orders(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    a, b = await two_orders(client, ws, w)
    ra = (await rows_of(client, ws, a["id"]))["C62"]
    result = await post(
        client, DEMAND_PO, po_body(w, [rivet_line(w, "200", [share(ra, "200")])]), ws.headers()
    )
    po_before = ok(await client.get(f"{PO}/{result['purchase_order']['id']}", headers=ws.headers()))

    # Revision 2 of the tote's BOM: more rivets.
    r = await client.put(
        f"{PRODUCTS}/{w.tote['id']}/bom",
        json={"lines": [{"component_product_id": w.rivet["id"], "quantity": "3", "unit": "C62"}]},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    ok(r)
    for so in (a, b):
        for row in (await rows_of(client, ws, so["id"])).values():
            assert (row["needs_review"], row["review_reason"]) == (True, "bom_revised")
            assert row["bom_revision"] == 1
    assert (await rows_of(client, ws, a["id"]))["C62"]["required_qty"] == "200.0000"
    assert (await rows_of(client, ws, a["id"]))["C62"]["covered_qty"] == "200.0000"
    po_after = ok(await client.get(f"{PO}/{po_before['id']}", headers=ws.headers()))
    assert po_after["lines"] == po_before["lines"]
    assert po_after["version"] == po_before["version"]
    assert await count(ws, PurchaseOrderLineDemand) == 1
    flagged = ok(await client.get(DEMAND, params={"needs_review": "true"}, headers=ws.headers()))
    assert {r["review_reason"] for c in flagged["items"] for r in c["rows"]} == {"bom_revised"}

    # Clearing the flag: 200 once, then 409.
    cleared = ok(
        await client.post(
            review(ra["id"]), json={"note": "Checked with production"}, headers=ws.headers()
        )
    )
    assert (cleared["needs_review"], cleared["review_reason"]) == (False, None)
    assert cleared["reviewed_at"] is not None
    assert cleared["required_qty"] == "200.0000"
    problem(
        await client.post(review(ra["id"]), json={}, headers=ws.headers()),
        409,
        "demand_not_flagged",
    )
    [reviewed] = await events(ws, "component_demand.reviewed", a["id"])
    assert reviewed.payload == {
        "component_demand_id": ra["id"],
        "sales_order_id": a["id"],
        "reason": "bom_revised",
    }
    [stored] = [d for d in await demand_rows(ws, a["id"]) if d.unit == "C62"]
    assert stored.reviewed_by is not None
    problem(await client.post(review(str(uuid.uuid4())), json={}, headers=ws.headers()), 404)

    # An amendment or a line cancellation flags every row of that order.
    ok(
        await client.post(
            f"{SO}/{a['id']}/amend",
            json={"reason": "Buyer changed the notes", "changes": {"notes": "Pack in tens"}},
            headers={**ws.headers(), "If-Match": f'W/"{a["version"]}"'},
        )
    )
    assert {r["review_reason"] for r in (await rows_of(client, ws, a["id"])).values()} == {
        "order_changed"
    }
    line_b = b["lines"][0]["id"]
    ok(
        await client.post(
            f"{SO}/{b['id']}/lines/{line_b}/cancel",
            json={"qty": "10", "reason": "Buyer reduced the order"},
            headers=ws.headers(),
        )
    )
    assert {r["review_reason"] for r in (await rows_of(client, ws, b["id"])).values()} == {
        "order_changed"
    }
    # Retiring the BOM flags the open orders' rows too.
    ok(await client.post(review(ra["id"]), json={}, headers=ws.headers()))
    r = await client.delete(
        f"{PRODUCTS}/{w.tote['id']}/bom", headers={**ws.headers(), "If-Match": 'W/"2"'}
    )
    assert r.status_code == 204, r.text
    assert (await rows_of(client, ws, a["id"]))["C62"]["review_reason"] == "bom_retired"
    assert await count(ws, PurchaseOrderLineDemand) == 1


# ---------------------------------------------------------------- AC7


async def test_other_workspace_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await world(client, ws)
    so = await order(client, ws, w, [so_line(w.tote, "100")])
    row = (await rows_of(client, ws, so["id"]))["C62"]
    theirs = await party(client, other_ws, "Other Supplier Synthetic", ["supplier"], "DE")
    problem(await client.get(procurement(so["id"]), headers=other_ws.headers()), 404)
    problem(
        await client.get(DEMAND, params={"sales_order_id": so["id"]}, headers=other_ws.headers()),
        404,
    )
    problem(await client.post(review(row["id"]), json={}, headers=other_ws.headers()), 404)
    body = {
        "supplier_id": theirs,
        "currency": "EUR",
        "lines": [
            {
                "product_id": w.rivet["id"],
                "quantity": "10",
                "unit": "C62",
                "shares": [share(row, "10")],
            }
        ],
    }
    problem(
        await client.post(DEMAND_PO, json=body, headers=other_ws.headers()), 404, "demand_not_found"
    )
    assert ok(await client.get(DEMAND, headers=other_ws.headers()))["items"] == []
    assert await count(other_ws, PurchaseOrder) == 0


async def test_entity_limited_member_sees_only_its_demand(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    entity_a, entity_b = await second_entity(client, ws)
    in_a = await order(client, ws, w, [so_line(w.tote, "100")], entity_id=entity_a)
    in_b = await order(client, ws, w, [so_line(w.tote, "50")], entity_id=entity_b)
    rows_b = await rows_of(client, ws, in_b["id"])
    assert {r["sales_order_id"] for r in rows_b.values()} == {in_b["id"]}
    assert {d.entity_id for d in await demand_rows(ws, in_b["id"])} == {uuid.UUID(entity_b)}
    member = await restricted(client, ws, entity_a)

    page = ok(await client.get(DEMAND, headers=member))
    seen = {r["sales_order_id"] for c in page["items"] for r in c["rows"]}
    assert seen == {in_a["id"]}
    owner = ok(await client.get(DEMAND, headers=ws.headers()))
    assert {r["sales_order_id"] for c in owner["items"] for r in c["rows"]} == {
        in_a["id"],
        in_b["id"],
    }
    problem(await client.get(procurement(in_b["id"]), headers=member), 404)
    problem(await client.get(DEMAND, params={"sales_order_id": in_b["id"]}, headers=member), 404)
    problem(await client.post(review(rows_b["C62"]["id"]), json={}, headers=member), 404)
    body = po_body(w, [rivet_line(w, "10", [share(rows_b["C62"], "10")])])
    problem(await client.post(DEMAND_PO, json=body, headers=member), 404, "demand_not_found")
    assert ok(await client.get(procurement(in_a["id"]), headers=member))["rows"]


# ---------------------------------------------------------------- AC8


async def test_viewer_cannot_raise_or_clear(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    so = await order(client, ws, w, [so_line(w.tote, "100")])
    row = (await rows_of(client, ws, so["id"]))["C62"]
    viewer = await ws.add_member(Role.VIEWER)
    seen = ok(await client.get(DEMAND, headers=viewer))["items"]
    assert seen
    # A viewer doesn't see suppliers: no preferred supplier, though the owner sees it.
    assert {c["preferred_supplier_id"] for c in seen} == {None}
    owner = ok(await client.get(DEMAND, headers=ws.headers()))["items"]
    rivet = next(c for c in owner if c["component_product_id"] == w.rivet["id"])
    assert rivet["preferred_supplier_id"] == w.supplier
    assert ok(await client.get(procurement(so["id"]), headers=viewer))["rows"]
    body = po_body(w, [rivet_line(w, "200", [share(row, "200")])])
    problem(await client.post(DEMAND_PO, json=body, headers=viewer), 403)
    problem(await client.post(review(row["id"]), json={}, headers=viewer), 403)
    assert await count(ws, PurchaseOrder) == 0
