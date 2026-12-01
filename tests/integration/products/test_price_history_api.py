"""A product's past prices from quotations and sales orders, by buyer (PRD-03h, ADR 0082)."""

from __future__ import annotations

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    QT,
    SO,
    create_quotation,
    line,
    sent_quotation,
    transition,
)
from tests.integration.products.support import PRODUCTS, ok, party, product

pytestmark = pytest.mark.asyncio


def url(product_id: str) -> str:
    return f"{PRODUCTS}/{product_id}/price-history"


async def test_sent_quotations_and_orders_show_by_buyer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    other_product = await product(client, ws)
    rhein = await party(client, ws, legal_name="Rhein Synthetic GmbH")
    busan = await party(client, ws, country="KR", legal_name="Busan Synthetic Co")
    h = ws.headers()
    draft = await create_quotation(client, ws, rhein["id"], [line(p["id"], "1000", "1.4000")])
    q1 = await sent_quotation(client, ws, rhein["id"], [line(p["id"], "1000", "1.3000")])
    await sent_quotation(client, ws, busan["id"], [line(p["id"], "500", "1.5000")], currency="EUR")
    await sent_quotation(client, ws, busan["id"], [line(other_product["id"], "10", "9.0000")])
    accepted = await client.post(f"{QT}/{q1['id']}/accept", json={}, headers=h)
    assert accepted.status_code in (200, 201), accepted.text

    page = await ok(await client.get(url(p["id"]), headers=h))
    kinds = sorted((i["kind"], i["buyer_name"], i["unit_price"]) for i in page["items"])
    assert kinds == [
        ("quotation", "Busan Synthetic Co", "1.5000"),
        ("quotation", "Rhein Synthetic GmbH", "1.3000"),
        ("sales_order", "Rhein Synthetic GmbH", "1.3000"),
    ]
    assert all(i["document_id"] != draft["id"] for i in page["items"])
    first = page["items"][0]
    assert {"ref", "status_label", "currency", "incoterm", "quantity", "unit", "priced_at"} <= set(
        first
    )
    buyers = {(b["buyer_name"], b["currency"]): b for b in page["buyers"]}
    rhein_usd = buyers[("Rhein Synthetic GmbH", "USD")]
    assert (rhein_usd["count"], rhein_usd["last_price"], rhein_usd["unit"]) == (2, "1.3000", "KGM")
    assert buyers[("Busan Synthetic Co", "EUR")]["count"] == 1

    with_drafts = await ok(
        await client.get(url(p["id"]), params={"include_drafts": "true"}, headers=h)
    )
    assert any(i["document_id"] == draft["id"] for i in with_drafts["items"])
    only_rhein = await ok(await client.get(url(p["id"]), params={"buyer": rhein["id"]}, headers=h))
    assert {i["buyer_id"] for i in only_rhein["items"]} == {rhein["id"]}
    eur = await ok(await client.get(url(p["id"]), params={"currency": "eur"}, headers=h))
    assert [i["currency"] for i in eur["items"]] == ["EUR"]
    orders = await ok(await client.get(url(p["id"]), params={"kind": "sales_order"}, headers=h))
    assert [i["kind"] for i in orders["items"]] == ["sales_order"]
    future = await ok(
        await client.get(url(p["id"]), params={"priced_from": "2099-01-01"}, headers=h)
    )
    assert (future["items"], future["buyers"]) == ([], [])


async def test_cancelled_orders_leave_and_pages_continue(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    buyer = await party(client, ws)
    h = ws.headers()
    for price in ("1.1000", "1.2000", "1.3000"):
        await sent_quotation(client, ws, buyer["id"], [line(p["id"], "100", price)])
    q = await sent_quotation(client, ws, buyer["id"], [line(p["id"], "100", "1.4000")])
    accepted = await ok(await client.post(f"{QT}/{q['id']}/accept", json={}, headers=h), 201)
    so_id = accepted["sales_order"]["id"]
    r = await transition(client, ws, f"{SO}/{so_id}", "cancelled", reason="Buyer withdrew")
    assert r.status_code == 200, r.text
    first = await ok(await client.get(url(p["id"]), params={"limit": "2"}, headers=h))
    assert len(first["items"]) == 2
    assert first["next_cursor"] is not None
    rest = await ok(
        await client.get(
            url(p["id"]), params={"limit": "2", "cursor": first["next_cursor"]}, headers=h
        )
    )
    seen = [i["line_id"] for i in first["items"] + rest["items"]]
    assert len(seen) == len(set(seen)) == 4  # four quotations; the cancelled order is left out
    assert rest["next_cursor"] is None
    r = await client.get(url(p["id"]), params={"cursor": "not-a-cursor"}, headers=h)
    assert r.status_code == 400


async def test_access(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    p = await product(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(url(p["id"]), headers=viewer)).status_code == 200
    assert (await client.get(url(p["id"]), headers=other_ws.headers())).status_code == 404
