"""The insurance declaration document (INS) prints the shipment's live insurance declaration:
policy number, insurer, clauses, certificate number once certified, insured value and premium
(#252, ADR 0354 "Declarations"; INS-01)."""

from __future__ import annotations

import html as html_lib
import re
from typing import Any

import httpx

from tests.integration.compose.support import GENERATED, generate, post, world
from tests.integration.conftest import Workspace

POLICIES = "/api/v1/insurance-policies"
DECLARATIONS = "/api/v1/insurance-declarations"
SECTION = "Declaration under the open cover"


def money(amount: str) -> dict[str, str]:
    return {"amount": amount, "currency": "USD"}


def policy_body() -> dict[str, Any]:
    return {
        "kind": "marine_open",
        "policy_no": "MOC-2026-001",
        "insurer_name": "Synthetic Marine Insurance",
        "currency": "USD",
        "valid_from": "2026-01-01",
        "valid_to": "2099-12-31",
        "marine": {
            "clauses": ["icc_a", "war", "strikes"],
            "modes": ["sea"],
            "per_shipment_limit": money("500000.00"),
            "annual_limit": None,
            "rate_pct": "0.0750",
            "min_premium": money("25.00"),
            "deductible": {"kind": "percent", "amount": None, "percent": "0.5"},
            "uplift_pct": "10",
            "declare_within_days": 0,
            "notice_days": 3,
        },
    }


def declaration_body(pol: dict[str, Any], shipment_id: str) -> dict[str, Any]:
    return {
        "policy_id": pol["id"],
        "shipment_id": shipment_id,
        "buyer_name": "Synthetic Buyer",
        "origin": "Port A",
        "destination": "Port B",
        "mode": "sea",
        "departure_date": "2030-12-12",
        "goods_description": "Industrial chemicals",
        "incoterm": "FOB",
        "invoice_value": money("100000.00"),
        "freight": money("4000.00"),
    }


async def html_of(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> str:
    r = await client.get(f"{GENERATED}/{generated_id}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return html_lib.unescape(r.text)


async def move(
    client: httpx.AsyncClient, ws: Workspace, decl: dict[str, Any], to: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(
        f"{DECLARATIONS}/{decl['id']}/transitions",
        json=to,
        headers={**ws.headers(), "If-Match": f'W/"{decl["version"]}"'},
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


async def test_ac5_ins_prints_declaration(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]

    # Without a declaration the document is as before: the 110 % default, no declaration block.
    plain = await html_of(client, ws, (await generate(client, ws, "INS", shipment_id=sid))["id"])
    assert SECTION not in plain
    assert "110% of invoice value" in plain

    pol = await post(client, ws, POLICIES, policy_body())
    decl = await post(client, ws, DECLARATIONS, declaration_body(pol, sid))

    # A draft prints the figures and the policy, not a certificate number.
    html = await html_of(client, ws, (await generate(client, ws, "INS", shipment_id=sid))["id"])
    for needle in (
        SECTION,
        decl["ref"],
        "<th>Policy no.</th><td>MOC-2026-001</td>",
        "<th>Insurer</th><td>Synthetic Marine Insurance</td>",
        "Institute Cargo Clauses (A); Institute War Clauses; Institute Strikes Clauses",
        '<th>CIF value</th><td class="num">USD 104,000.00</td>',
        '<th>Insured value</th><td class="num">USD 114,400.00</td>',
        '<th>Premium</th><td class="num">USD 85.80</td>',
        '<th>Uplift</th><td class="num">10 %</td>',
        "Draft (not yet declared)",
    ):
        assert needle in html, needle
    assert "Certificate no." not in html
    # The block is in the body, not inside the page heading (<h1>).
    heading = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.DOTALL)
    assert heading is not None
    assert "INSURANCE DECLARATION" in heading.group(1)
    assert SECTION not in heading.group(1)
    assert decl["ref"] not in heading.group(1)
    assert decl["ref"].startswith("INSD/")
    # The insured value of the header is the declared one, not the 110 % default.
    assert "110% of invoice value" not in html

    declared = await move(client, ws, decl, {"to": "declared"})
    certified = await move(client, ws, declared, {"to": "certified", "certificate_no": "CERT-7781"})
    assert certified["status"] == "certified"
    html = await html_of(client, ws, (await generate(client, ws, "INS", shipment_id=sid))["id"])
    for needle in (
        "<th>Certificate no.</th><td>CERT-7781</td>",
        "Certified",
        "USD 114,400.00",
        "USD 85.80",
    ):
        assert needle in html, needle


async def test_a_cancelled_declaration_is_not_printed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    pol = await post(client, ws, POLICIES, policy_body())
    decl = await post(client, ws, DECLARATIONS, declaration_body(pol, sid))
    await move(client, ws, decl, {"to": "cancelled", "reason": "Sailing moved"})
    html = await html_of(client, ws, (await generate(client, ws, "INS", shipment_id=sid))["id"])
    assert SECTION not in html
    assert "110% of invoice value" in html
