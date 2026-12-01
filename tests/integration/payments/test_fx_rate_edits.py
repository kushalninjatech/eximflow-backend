"""Correcting and archiving exchange rates (ADR 0102): versioned, archived not deleted, and a rate
that priced a payment match can't change underneath it."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import allocate, get, rows, undo
from tests.integration.payments.support import (
    FX,
    NOW,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
)

EUR_USD = {"base": "EUR", "quote": "USD", "rate_date": "2026-12-01", "rate": "1.08"}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _rate(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    return await post(client, FX, {**EUR_USD, **kw}, ws.headers())


async def _used(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """A EUR payment matched to a USD invoice at the recorded rate."""
    rate = await _rate(client, ws)
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, price="1.0800", qty="1000")  # USD 1,080.00
    inv = await invoice(client, ws, so["id"])
    p = await payment(client, ws, "1000.00", currency="EUR")
    result = await allocate(client, ws, p["id"], inv["id"], "1000.00", fx_rate_id=rate["id"])
    assert result["invoices"][0]["status"] == "paid"
    return {"rate": rate, "payment": result["payment"], "invoice": inv}


async def test_correct_an_unused_rate(client: httpx.AsyncClient, ws: Workspace) -> None:
    rate = await _rate(client, ws)
    assert rate["version"] == 1
    url = f"{FX}/{rate['id']}"
    assert (await client.patch(url, json={"rate": "1.09"}, headers=ws.headers())).status_code == 428
    fixed = ok(
        await client.patch(
            url,
            json={"rate": "1.09123457", "source": "bank"},
            headers=if_match(ws.headers(), rate["version"]),
        )
    )
    assert (fixed["rate"], fixed["source"], fixed["version"]) == ("1.09123457", "bank", 2)
    stale = await client.patch(
        url, json={"rate": "1.1"}, headers=if_match(ws.headers(), rate["version"])
    )
    assert stale.status_code == 412
    same = ok(await client.patch(url, json={"source": "bank"}, headers=if_match(ws.headers(), 2)))
    assert same["version"] == 2  # nothing changed
    audit = await rows(
        ws, "SELECT changes FROM audit_log WHERE subject_id = :id ORDER BY id", id=rate["id"]
    )
    assert audit[-1][0]["rate"] == {"from": "1.08000000", "to": "1.09123457"}


async def test_a_correction_cannot_collide_with_another_live_rate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _rate(client, ws)
    other = await _rate(client, ws, rate_date="2026-11-30")
    r = await client.patch(
        f"{FX}/{other['id']}",
        json={"rate_date": "2026-12-01"},
        headers=if_match(ws.headers(), other["version"]),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "fx_rate_taken"


async def test_a_used_rate_cannot_change_or_be_archived(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _used(client, ws)
    rate = made["rate"]
    url = f"{FX}/{rate['id']}"
    r = await client.patch(url, json={"rate": "1.10"}, headers=if_match(ws.headers(), 1))
    assert r.status_code == 409
    details = r.json()["details"]
    assert details["code"] == "fx_rate_in_use"
    assert details["allocations"] == 1
    assert details["invoices"] == [made["invoice"]["ref"]]
    archived = await client.delete(url, headers=if_match(ws.headers(), 1))
    assert archived.status_code == 409
    assert archived.json()["details"]["code"] == "has_dependents"
    upsert = await client.post(FX, json={**EUR_USD, "rate": "1.11"}, headers=ws.headers())
    assert upsert.status_code == 409
    # Undo the match and the rate can be corrected.
    await undo(client, ws, made["payment"], made["payment"]["allocations"][0]["id"])
    fixed = ok(await client.patch(url, json={"rate": "1.10"}, headers=if_match(ws.headers(), 1)))
    assert fixed["rate"] == "1.10000000"


async def test_archive_hides_and_frees_the_slot(client: httpx.AsyncClient, ws: Workspace) -> None:
    rate = await _rate(client, ws)
    url = f"{FX}/{rate['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    archived = ok(await client.delete(url, headers=if_match(ws.headers(), rate["version"])))
    assert archived["archived_at"] is not None
    assert (await get(client, FX, ws.headers()))["items"] == []
    shown = await get(client, f"{FX}?include_archived=true", ws.headers())
    assert [x["id"] for x in shown["items"]] == [rate["id"]]
    again = await client.patch(
        url, json={"rate": "1"}, headers=if_match(ws.headers(), archived["version"])
    )
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "subject_archived"
    fresh = await _rate(client, ws, rate="1.07")
    assert fresh["id"] != rate["id"]
    # An archived rate is not offered to new matches.
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, price="1.0800", qty="1000")
    inv = await invoice(client, ws, so["id"])
    p = await payment(client, ws, "1000.00", currency="EUR")
    r = await client.post(
        f"/api/v1/payments/{p['id']}/allocate",
        json={"lines": [{"invoice_id": inv["id"], "amount": "100.00", "fx_rate_id": rate["id"]}]},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "allocation_needs_rate"


async def test_only_admins_see_archived_rates(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await ws.add_member(Role.FINANCE)
    r = await client.get(f"{FX}?include_archived=true", headers=finance)
    assert r.status_code == 403


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.ADMIN])
async def test_only_finance_edits_rates(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    rate = await _rate(client, ws)
    headers = if_match(await ws.add_member(role), rate["version"])
    url = f"{FX}/{rate['id']}"
    assert (await client.patch(url, json={"rate": "1"}, headers=headers)).status_code == 403
    assert (await client.delete(url, headers=headers)).status_code == 403


async def test_other_workspace_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    rate = await _rate(client, ws)
    url = f"{FX}/{rate['id']}"
    headers = if_match(other_ws.headers(), rate["version"])
    assert (await client.patch(url, json={"rate": "1"}, headers=headers)).status_code == 404
    assert (await client.delete(url, headers=headers)).status_code == 404
