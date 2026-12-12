"""The bank receipt lists the scrip-sale receipts that use it (#910, RCP-02): reversed ones stay
listed and stop counting; one query; permission, tenant and entity isolation. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.scrip import Scrip
from tests.integration.conftest import Workspace
from tests.integration.masters.support import dubai_entity
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, PAYMENTS, if_match, ok, party, payment
from tests.integration.reports.support import counting

SCRIPS = f"{API}/scrips"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def record(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    body = {
        "number": f"RODTEP-2026-SYN-{uuid.uuid4().hex[:5].upper()}",
        "programme_code": "RODTEP",
        "currency": "INR",
        "face_value": "125000",
        "issued_on": "2026-11-20",
    }
    return ok(await client.post(SCRIPS, json=body, headers=ws.headers()), 201)


async def sell(
    client: httpx.AsyncClient, ws: Workspace, s: dict[str, Any], **kw: Any
) -> dict[str, Any]:
    r = await client.post(
        f"{SCRIPS}/{s['id']}/transfer",
        json={"amount": "125000", "counterparty": "Synthetic Imports LLP", "price": "122500", **kw},
        headers=if_match(ws.headers(), s["version"]),
    )
    return ok(r)


async def receive(
    client: httpx.AsyncClient, ws: Workspace, s: dict[str, Any], amount: str, **kw: Any
) -> dict[str, Any]:
    mid = s["movements"][0]["id"]
    r = await client.post(
        f"{SCRIPS}/{s['id']}/movements/{mid}/receipts",
        json={"amount": amount, **kw},
        headers=if_match(ws.headers(), s["version"]),
    )
    return ok(r)


async def unreceive(
    client: httpx.AsyncClient, ws: Workspace, s: dict[str, Any], receipt_id: str, reason: str
) -> dict[str, Any]:
    mid = s["movements"][0]["id"]
    r = await client.delete(
        f"{SCRIPS}/{s['id']}/movements/{mid}/receipts/{receipt_id}",
        params={"reason": reason},
        headers=if_match(ws.headers(), s["version"]),
    )
    return ok(r)


async def get_payment(
    client: httpx.AsyncClient, ws: Workspace, pid: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    return ok(await client.get(f"{PAYMENTS}/{pid}", headers=headers or ws.headers()))


async def two_uses(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """INR 100,000 receipt: 60,000 on scrip A's sale, 15,000 on scrip B's sale."""
    buyer = await party(client, ws, "Synthetic Imports LLP", ["customer"], contact=False)
    a = await sell(client, ws, await record(client, ws), buyer_party_id=buyer)
    b = await sell(client, ws, await record(client, ws), counterparty="Synthetic Traders Pvt Ltd")
    bank = await payment(client, ws, "100000", currency="INR")
    a2 = await receive(client, ws, a, "60000", payment_id=bank["id"], reference="UTR-SYN-0001")
    b2 = await receive(client, ws, b, "15000", payment_id=bank["id"])
    return {"bank": bank, "buyer": buyer, "a": a2, "b": b2}


def live(s: dict[str, Any]) -> list[dict[str, Any]]:
    return list(s["movements"][0]["receipts"])


async def test_ac1_receipt_lists_its_scrip_sale_uses(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    empty = await payment(client, ws, "500", currency="INR")
    assert empty["scrip_sale_uses"] == []
    assert empty["scrip_sales_amount"] == "0.0000"

    made = await two_uses(client, ws)
    got = await get_payment(client, ws, made["bank"]["id"])
    assert got["allocated_amount"] == "75000.0000"
    assert got["unallocated_amount"] == "25000.0000"
    assert got["scrip_sales_amount"] == "75000.0000"
    first, second = got["scrip_sale_uses"]
    a, b = made["a"], made["b"]
    assert first == {
        "receipt_id": live(a)[0]["id"],
        "scrip_id": a["id"],
        "scrip_number": a["number"],
        "programme_code": "RODTEP",
        "scrip_archived": False,
        "movement_id": a["movements"][0]["id"],
        "counterparty": "Synthetic Imports LLP",
        "buyer_party_id": made["buyer"],
        "amount": "60000.0000",
        "received_on": "2026-12-01",
        "reference": "UTR-SYN-0001",
        "reversed_at": None,
        "reversal_reason": None,
    }
    assert second["scrip_id"] == b["id"]
    assert second["counterparty"] == "Synthetic Traders Pvt Ltd"
    assert second["buyer_party_id"] is None
    assert (second["amount"], second["reference"]) == ("15000.0000", None)

    # A scrip receipt without a bank receipt never shows up on one.
    plain = await sell(client, ws, await record(client, ws))
    await receive(client, ws, plain, "10")
    again = await get_payment(client, ws, made["bank"]["id"])
    assert len(again["scrip_sale_uses"]) == 2


async def test_ac2_reversed_uses_are_listed_and_not_counted(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await two_uses(client, ws)
    a, b = made["a"], made["b"]
    await unreceive(client, ws, a, live(a)[0]["id"], "Wrong sale")
    got = await get_payment(client, ws, made["bank"]["id"])
    assert got["scrip_sales_amount"] == "15000.0000"
    assert got["allocated_amount"] == "15000.0000"
    assert got["unallocated_amount"] == "85000.0000"
    first, second = got["scrip_sale_uses"]
    assert first["scrip_id"] == a["id"]
    assert first["amount"] == "60000.0000"
    assert first["reversal_reason"] == "Wrong sale"
    assert first["reversed_at"] is not None
    assert (second["reversed_at"], second["reversal_reason"]) == (None, None)

    # An archived scrip still lists its receipt, flagged.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(update(Scrip).where(Scrip.id == uuid.UUID(b["id"])).values(archived_at=NOW))
    after = await get_payment(client, ws, made["bank"]["id"])
    assert [u["scrip_archived"] for u in after["scrip_sale_uses"]] == [False, True]
    assert after["scrip_sales_amount"] == "15000.0000"

    # Recorded again after a reversal: two rows, one reversed and one live.
    c = await sell(client, ws, await record(client, ws))
    c1 = await receive(client, ws, c, "1000", payment_id=made["bank"]["id"])
    c2 = await unreceive(client, ws, c1, live(c1)[0]["id"], "Typo")
    await receive(client, ws, c2, "1000", payment_id=made["bank"]["id"])
    final = await get_payment(client, ws, made["bank"]["id"])
    mine = [u for u in final["scrip_sale_uses"] if u["scrip_id"] == c["id"]]
    assert sorted(u["reversed_at"] is None for u in mine) == [False, True]
    assert final["scrip_sales_amount"] == "16000.0000"


async def test_ac3_one_query_and_write_responses(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    bank = await payment(client, ws, "100000", currency="INR")
    assert bank["scrip_sale_uses"] == []
    sold = await sell(client, ws, await record(client, ws))
    s1 = await receive(client, ws, sold, "1000", payment_id=bank["id"])
    with counting(api_engine) as few:
        one = await get_payment(client, ws, bank["id"])
    s2 = await receive(client, ws, s1, "1000", payment_id=bank["id"])
    await receive(client, ws, s2, "1000", payment_id=bank["id"])
    with counting(api_engine) as many:
        three = await get_payment(client, ws, bank["id"])
    assert (len(one["scrip_sale_uses"]), len(three["scrip_sale_uses"])) == (1, 3)
    assert len(many) == len(few), (len(few), len(many))


async def test_ac4_permission_tenant_and_entity_scope(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await two_uses(client, ws)
    pid = made["bank"]["id"]
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(f"{PAYMENTS}/{pid}", headers=ops)).status_code == 403

    theirs = await payment(client, other_ws, "100", currency="INR")
    assert theirs["scrip_sale_uses"] == []
    own = await get_payment(client, other_ws, theirs["id"])
    assert (own["scrip_sale_uses"], own["scrip_sales_amount"]) == ([], "0.0000")
    assert (await client.get(f"{PAYMENTS}/{pid}", headers=other_ws.headers())).status_code == 404

    dxb = await dubai_entity(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    me = ok(await client.get(f"{API}/me", headers=finance))
    members = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    member = next(m for m in members if m["user_id"] == me["user_id"])
    ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    # The entity scope hides another entity's receipt on a read: 404, no scrip uses leak
    # (the ticket expected 403 entity_forbidden; the existing guard answers 404 on GET).
    r = await client.get(f"{PAYMENTS}/{pid}", headers=finance)
    assert r.status_code == 404
    assert "scrip_sale_uses" not in r.json()
