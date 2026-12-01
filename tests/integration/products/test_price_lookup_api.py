"""`GET /price-lists/lookup` on the real database (QUO-02, ADR 0083): buyer list beats country
list beats general; validity; MOQ and breaks; units; currency and Incoterm; the explanation."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.products.support import (
    LISTS,
    PRODUCTS,
    code,
    line,
    lookup,
    match,
    ok,
    packing,
    party,
    price_list,
    product,
    save_lines,
)

pytestmark = pytest.mark.asyncio


async def _setup(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    p = await product(client, ws)
    buyer = await party(client, ws, country="DE")
    other = await party(client, ws, country="US")
    dutch = await party(client, ws, country="NL")
    general = await price_list(client, ws, name="General")
    await save_lines(
        client, ws, general,
        [line(p["id"], "1.3000", moq="200", breaks=[{"min_quantity": "1000", "unit_price": "1.2000"}])],
        activate=True,
    )  # fmt: skip
    special = await price_list(client, ws, name="Rhein special", buyer_ids=[buyer["id"]])
    await save_lines(
        client, ws, special,
        [line(p["id"], "1.2500", breaks=[{"min_quantity": "5000", "unit_price": "1.1000"}])],
        activate=True,
    )  # fmt: skip
    benelux = await price_list(client, ws, name="Benelux", countries=["NL", "BE"])
    await save_lines(client, ws, benelux, [line(p["id"], "1.2800")], activate=True)
    return {
        "product": p,
        "buyer": buyer,
        "other": other,
        "dutch": dutch,
        "general": general,
        "special": special,
        "benelux": benelux,
    }


async def test_buyer_country_and_general_lists(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await _setup(client, ws)
    pid = s["product"]["id"]
    got = await lookup(
        client, ws, product=pid, buyer=s["buyer"]["id"], date="2026-06-01", qty="6000"
    )
    assert got["found"] is True
    m = got["match"]
    assert (m["price_list_ref"], m["scope"], m["unit_price"], m["break_min_quantity"]) == (
        s["special"]["ref"],
        "buyer",
        "1.1000",
        "5000.0000",
    )
    assert m["source_ref"].startswith(s["special"]["ref"])
    assert "buyer's own list" in got["explanation"]
    outcomes = {c["price_list_ref"]: c["outcome"] for c in got["candidates"]}
    assert outcomes == {
        s["special"]["ref"]: "matched",
        s["general"]["ref"]: "outranked",
        s["benelux"]["ref"]: "buyer_not_covered",
    }
    got = await lookup(
        client, ws, product=pid, buyer=s["other"]["id"], date="2026-06-01", qty="1500"
    )
    assert (got["match"]["price_list_ref"], got["match"]["unit_price"]) == (
        s["general"]["ref"],
        "1.2000",
    )
    got = await lookup(
        client, ws, product=pid, buyer=s["dutch"]["id"], date="2026-06-01", qty="300"
    )
    assert (got["match"]["scope"], got["match"]["unit_price"]) == ("country", "1.2800")
    got = await lookup(client, ws, product=pid, date="2026-06-01")
    assert (got["match"]["scope"], got["match"]["unit_price"]) == ("general", "1.3000")


async def test_validity_moq_currency_and_incoterm(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await _setup(client, ws)
    pid, other = s["product"]["id"], s["other"]["id"]
    got = await lookup(client, ws, product=pid, buyer=other, date="2027-01-01")
    assert got["found"] is False
    assert {c["outcome"] for c in got["candidates"]} >= {"not_valid_on_date"}
    assert "No active price list" in got["explanation"]
    got = await lookup(client, ws, product=pid, buyer=other, date="2026-06-01", qty="100")
    assert got["found"] is False
    general = next(c for c in got["candidates"] if c["price_list_ref"] == s["general"]["ref"])
    assert (general["outcome"], general["unit_price"]) == ("below_moq", None)
    got = await lookup(client, ws, product=pid, buyer=other, date="2026-06-01", currency="EUR")
    assert got["found"] is False
    got = await lookup(client, ws, product=pid, buyer=other, date="2026-06-01", incoterm="CIF")
    assert got["found"] is False
    got = await lookup(
        client, ws, product=pid, buyer=other, date="2026-06-01", currency="usd", incoterm="FOB"
    )
    assert got["found"] is True


async def test_draft_and_archived_lists_do_not_price(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    draft = await price_list(client, ws, name="Draft")
    await save_lines(client, ws, draft, [line(p["id"])])
    got = await lookup(client, ws, product=p["id"], date="2026-06-01")
    assert got["found"] is False
    assert [c["outcome"] for c in got["candidates"]] == ["not_active"]
    live = await price_list(client, ws, name="Live")
    saved = await save_lines(client, ws, live, [line(p["id"], "2.0000")], activate=True)
    assert (await lookup(client, ws, product=p["id"], date="2026-06-01"))["found"] is True
    await ok(
        await client.delete(
            f"{LISTS}/{live['id']}", headers={**ws.headers(), **match(saved["version"])}
        ),
        204,
    )
    got = await lookup(client, ws, product=p["id"], date="2026-06-01")
    assert got["found"] is False
    assert [c["price_list_ref"] for c in got["candidates"]] == [draft["ref"]]


async def test_units_and_packings(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    h = ws.headers()
    current = await ok(await client.get(f"{PRODUCTS}/{p['id']}/units", headers=h))
    await ok(
        await client.put(
            f"{PRODUCTS}/{p['id']}/units",
            json={"conversions": [{"unit": "TNE"}]},
            headers={**h, **match(current["version"])},
        )
    )
    d = await packing(client, ws, p["id"])
    pl = await price_list(client, ws)
    await save_lines(
        client, ws, pl,
        [line(p["id"], "1.2500"), line(p["id"], "1.3500", packing_id=d["id"])],
        activate=True,
    )  # fmt: skip
    got = await lookup(client, ws, product=p["id"], date="2026-06-01", qty="2", unit="TNE")
    m = got["match"]
    assert (m["unit"], m["quantity_in_line_unit"], m["unit_price"]) == (
        "KGM",
        "2000.0000",
        "1.2500",
    )
    assert m["unit_price_per_asked_unit"] == "1250.0000"
    got = await lookup(client, ws, product=p["id"], date="2026-06-01", packing=d["id"])
    assert (got["match"]["packing_id"], got["match"]["unit_price"]) == (d["id"], "1.3500")
    got = await lookup(client, ws, product=p["id"], date="2026-06-01", unit="C62")
    assert got["found"] is False
    assert {c["outcome"] for c in got["candidates"]} == {"unit_not_convertible"}


async def test_lookup_errors(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    p = await product(client, ws)
    h = ws.headers()
    theirs = await party(client, other_ws)
    r = await client.get(
        f"{LISTS}/lookup", params={"product": p["id"], "buyer": theirs["id"]}, headers=h
    )
    assert r.status_code == 404
    r = await client.get(f"{LISTS}/lookup", params={"product": p["id"]}, headers=other_ws.headers())
    assert r.status_code == 404
    assert (await client.get(f"{LISTS}/lookup", headers=h)).status_code == 422
    r = await client.get(f"{LISTS}/lookup", params={"product": p["id"], "qty": "-1"}, headers=h)
    assert r.status_code == 422
    await ok(await client.delete(f"{PRODUCTS}/{p['id']}", headers={**h, **match(1)}), 204)
    r = await client.get(f"{LISTS}/lookup", params={"product": p["id"]}, headers=h)
    assert (r.status_code, code(r)) == (409, "subject_archived")
    viewer = await ws.add_member(Role.VIEWER)
    q = await product(client, ws)
    r = await client.get(f"{LISTS}/lookup", params={"product": q["id"]}, headers=viewer)
    assert r.status_code == 200
