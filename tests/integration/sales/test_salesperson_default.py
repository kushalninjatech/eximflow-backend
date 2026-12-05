"""The salesperson on parties and sales orders (#299 AC8, ADR 0394 Sales section): a buyer's
salesperson is an active member, new orders for the buyer start with them (else the creator when
they are in sales), the order's salesperson can be changed while it is open (audited), reads carry
the name, and the sales report groups and filters by the order's value ("Unassigned" when none)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.reports.support import (
    API,
    SO,
    ok,
    order,
    party,
    product,
    report,
    so_line,
)

pytestmark = pytest.mark.asyncio
PARTIES = f"{API}/parties"


async def user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    return str((await ok(await client.get(f"{API}/me", headers=headers)))["user_id"])


async def patch_party(
    client: httpx.AsyncClient, ws: Workspace, party_id: str, body: dict[str, Any]
) -> httpx.Response:
    current = await ok(await client.get(f"{PARTIES}/{party_id}", headers=ws.headers()))
    return await client.patch(
        f"{PARTIES}/{party_id}",
        json=body,
        headers={**ws.headers(), "If-Match": f'"{current["version"]}"'},
    )


async def patch_order(
    client: httpx.AsyncClient,
    ws: Workspace,
    so_id: str,
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    h = headers or ws.headers()
    current = await ok(await client.get(f"{SO}/{so_id}", headers=h))
    return await client.patch(
        f"{SO}/{so_id}", json=body, headers={**h, "If-Match": f'"{current["version"]}"'}
    )


def code(r: httpx.Response, status: int) -> str:
    assert r.status_code == status, r.text
    return str((r.json().get("details") or {}).get("code"))


async def test_party_salesperson_is_an_active_member(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    seller = await ws.add_member(Role.SALES, name="Sana Synthetic Seller")
    seller_id = await user_id(client, seller)
    body = {
        "legal_name": "Aurora Buyer Synthetic",
        "roles": ["customer"],
        "country": "DE",
        "salesperson_user_id": seller_id,
    }
    created = await ok(await client.post(PARTIES, json=body, headers=ws.headers()), 201)
    assert created["salesperson_user_id"] == seller_id
    assert created["salesperson_name"] == "Sana Synthetic Seller"
    got = await ok(await client.get(f"{PARTIES}/{created['id']}", headers=ws.headers()))
    assert got["salesperson_name"] == "Sana Synthetic Seller"
    listed = await ok(await client.get(PARTIES, headers=ws.headers()))
    mine = next(p for p in listed["items"] if p["id"] == created["id"])
    assert mine["salesperson_name"] == "Sana Synthetic Seller"
    # A member of another workspace, or no user at all: 422.
    stranger = await user_id(client, other_ws.headers())
    for bad in (stranger, str(uuid.uuid4())):
        r = await client.post(
            PARTIES, json={**body, "salesperson_user_id": bad}, headers=ws.headers()
        )
        assert code(r, 422) == "salesperson_not_member"
        r = await patch_party(client, ws, created["id"], {"salesperson_user_id": bad})
        assert code(r, 422) == "salesperson_not_member"
    # Cleared, audited.
    cleared = await ok(await patch_party(client, ws, created["id"], {"salesperson_user_id": None}))
    assert (cleared["salesperson_user_id"], cleared["salesperson_name"]) == (None, None)
    audit = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": created["id"]},
            headers=ws.headers(),
        )
    )
    assert audit["items"][0]["changes"]["salesperson_user_id"] == {"from": seller_id, "to": None}


async def test_ac8_order_defaults_to_the_buyers_salesperson(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    seller = await ws.add_member(Role.SALES, name="Sana Synthetic Seller")
    seller_id = await user_id(client, seller)
    other = await ws.add_member(Role.SALES, name="Omar Synthetic Seller")
    other_id = await user_id(client, other)
    buyer = await party(client, ws, "Default Buyer Synthetic", ["customer"])
    await ok(await patch_party(client, ws, buyer, {"salesperson_user_id": seller_id}))
    p = await product(client, ws)
    so = await order(client, ws, buyer, [so_line(p, "100", "10.0000")])
    assert (so["salesperson_user_id"], so["salesperson_name"]) == (
        seller_id,
        "Sana Synthetic Seller",
    )
    listed = await ok(await client.get(SO, headers=ws.headers()))
    assert next(o for o in listed["items"] if o["id"] == so["id"])["salesperson_name"] == (
        "Sana Synthetic Seller"
    )
    # Changed on the (confirmed, still open) order; audited.
    changed = await ok(await patch_order(client, ws, so["id"], {"salesperson_user_id": other_id}))
    assert (changed["salesperson_user_id"], changed["salesperson_name"]) == (
        other_id,
        "Omar Synthetic Seller",
    )
    audit = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "sales_order", "subject_id": so["id"]},
            headers=ws.headers(),
        )
    )
    assert audit["items"][0]["changes"]["salesperson_user_id"] == {
        "from": seller_id,
        "to": other_id,
    }
    r = await patch_order(client, ws, so["id"], {"salesperson_user_id": str(uuid.uuid4())})
    assert code(r, 422) == "salesperson_not_member"
    # An explicit salesperson on create wins over the buyer's.
    body = {
        "customer_id": buyer,
        "currency": "USD",
        "incoterm": "FOB",
        "lines": [so_line(p, "1", "1.0000")],
        "salesperson_user_id": other_id,
    }
    explicit = await ok(await client.post(SO, json=body, headers=ws.headers()), 201)
    assert explicit["salesperson_user_id"] == other_id
    bad = await client.post(
        SO, json={**body, "salesperson_user_id": str(uuid.uuid4())}, headers=ws.headers()
    )
    assert code(bad, 422) == "salesperson_not_member"
    # The report groups and filters by the order's value.
    by_person = await report(client, ws.headers(), "sales", group_by="salesperson")
    names = {r["values"]["dimension"] for r in by_person["rows"]}
    assert "Omar Synthetic Seller" in names
    assert "Sana Synthetic Seller" not in names
    only = await report(
        client, ws.headers(), "sales", filters={"salesperson": other_id}, group_by="buyer"
    )
    assert [r["values"]["orders"] for r in only["rows"]] == [1]
    # Cleared: the order is "Unassigned".
    await ok(await patch_order(client, ws, so["id"], {"salesperson_user_id": None}))
    by_person = await report(client, ws.headers(), "sales", group_by="salesperson")
    assert [r["values"]["dimension"] for r in by_person["rows"]] == ["Unassigned"]


async def test_ac8_fallbacks(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    buyer = await party(client, ws, "No Salesperson Buyer Synthetic", ["customer"])
    # The owner is not in sales: no salesperson.
    so = await order(client, ws, buyer, [so_line(p, "1", "1.0000")], confirm=False)
    assert so["salesperson_user_id"] is None
    # A member in sales creating the order becomes its salesperson (the buyer has none).
    seller = await ws.add_member(Role.SALES, name="Sana Synthetic Seller")
    seller_id = await user_id(client, seller)
    body = {
        "customer_id": buyer,
        "currency": "USD",
        "incoterm": "FOB",
        "lines": [so_line(p, "1", "1.0000")],
    }
    mine = await ok(await client.post(SO, json=body, headers=seller), 201)
    assert (mine["salesperson_user_id"], mine["salesperson_name"]) == (
        seller_id,
        "Sana Synthetic Seller",
    )
    # An explicit null on create leaves it empty.
    none = await ok(
        await client.post(SO, json={**body, "salesperson_user_id": None}, headers=seller), 201
    )
    assert none["salesperson_user_id"] is None
    # The buyer's salesperson wins over the creator, while still a member.
    other = await ws.add_member(Role.SALES, name="Omar Synthetic Seller")
    other_id = await user_id(client, other)
    await ok(await patch_party(client, ws, buyer, {"salesperson_user_id": other_id}))
    theirs = await ok(await client.post(SO, json=body, headers=seller), 201)
    assert theirs["salesperson_user_id"] == other_id
