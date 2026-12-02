"""An advance held for the order (ADR 0121) on the shipment's documents, on the real database: the
CI takes it off the total, the bill of exchange draws only the balance, and the Document check
compares that balance with the LC. Before, a USD 20,000 invoice with USD 6,000 received in advance
was "over" a USD 14,000 LC (a blocking discrepancy) and the bill drew USD 20,000 under it (found
by the core v1 acceptance test, step 7b)."""

from __future__ import annotations

from typing import Any

import httpx

from app.core import clock
from app.services.compose.agreement import extract_fields
from tests.integration.compose.support import GEN, World, generate, post, world
from tests.integration.conftest import Workspace

API = "/api/v1"


async def hold_advance(client: httpx.AsyncClient, ws: Workspace, w: World) -> dict[str, Any]:
    received = await post(
        client,
        ws,
        f"{API}/payments",
        {
            "amount": "6000.00",
            "currency": "USD",
            "value_date": clock.now().date().isoformat(),
            "payer_party_id": w.customer,
            "sales_order_id": w.sales_order["id"],
        },
    )
    [advance] = received["advances"]
    assert advance["status"] == "held"
    return dict(advance)


async def html(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> dict[str, Any]:
    r = await client.get(f"{API}/generated-documents/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return extract_fields(r.text)


def lc_findings(gen: dict[str, Any]) -> list[str]:
    return [f["rule_key"] for f in gen["findings"] if f["rule_key"].startswith("lc.amount")]


async def test_the_advance_is_deducted_and_only_the_balance_drawn_under_the_lc(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="14000,00")
    await hold_advance(client, ws, w)
    sid = w.shipment["id"]

    ci = await generate(client, ws, "CI", shipment_id=sid)
    assert (ci["status"], lc_findings(ci)) == ("proposed", [])
    fields = await html(client, ws, ci)
    assert (fields["invoice.amount"], fields["totals.amount_due"]) == (["20,000.00"], ["14,000.00"])
    assert fields["totals.advance_received"] == ["6,000.00"]
    for doc_type in ("DRAFT", "LC_COVER"):
        gen = await generate(client, ws, doc_type, shipment_id=sid)
        drawn = await html(client, ws, gen)
        assert drawn["bill.amount"] == ["14,000.00"], doc_type
        assert "invoice.amount" not in drawn, doc_type


async def test_without_an_advance_the_lc_amount_check_still_blocks(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="14000,00")
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert ci["status"] == "blocked"
    assert lc_findings(ci) == ["lc.amount_within_tolerance"]
    assert "totals.amount_due" not in await html(client, ws, ci)


async def test_a_released_advance_is_not_deducted(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws, lc_amount="14000,00")
    advance = await hold_advance(client, ws, w)
    r = await client.post(
        f"{API}/advances/{advance['id']}/release",
        json={"reason": "Order cancelled; refunded"},
        headers={**ws.headers(), "If-Match": f'W/"{advance["version"]}"'},
    )
    assert r.status_code == 200, r.text
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert lc_findings(ci) == ["lc.amount_within_tolerance"]
    assert "totals.advance_received" not in await html(client, ws, ci)


async def test_an_advance_in_another_currency_is_not_deducted(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="14000,00")
    received = await post(
        client,
        ws,
        f"{API}/payments",
        {
            "amount": "5500.00",
            "currency": "EUR",
            "value_date": clock.now().date().isoformat(),
            "payer_party_id": w.customer,
            "sales_order_id": w.sales_order["id"],
        },
    )
    assert received["advances"][0]["currency"] == "EUR"
    r = await client.post(GEN, json={"type": "CI", "shipment_id": w.shipment["id"]},
                          headers=ws.headers())  # fmt: skip
    assert r.status_code == 201, r.text
    assert "totals.advance_received" not in await html(client, ws, r.json())
