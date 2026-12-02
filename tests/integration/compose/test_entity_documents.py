"""Generated documents print the legal entity of their record (ADR 0130): a Dubai order's
proforma shows the Dubai entity, its registrations and its own bank account, numbered in its
series; the default entity's documents keep printing the company profile."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from tests.access_support import IEC, IN_ACCOUNT, IN_SWIFT
from tests.integration.compose.support import GENERATED, generate, world
from tests.integration.conftest import Workspace
from tests.integration.orders_support import SO, line, party, product

API = "/api/v1"
# ISO 13616 example IBAN for the UAE (synthetic).
AE_IBAN = "AE070331234567890123456"


async def ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


async def _account(client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]) -> None:
    await ok(await client.post(f"{API}/bank-accounts", json=body, headers=ws.headers()), 201)


async def _proforma_html(client: httpx.AsyncClient, ws: Workspace, so_id: str) -> tuple[str, str]:
    issued = await ok(
        await client.post(f"{SO}/{so_id}/issue-proforma", json={}, headers=ws.headers())
    )
    generated = issued["proforma_document"]["generated_document_id"]
    r = await client.get(f"{GENERATED}/{generated}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return str(issued["pi_number"]), r.text


async def test_a_dubai_order_prints_the_dubai_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await ok(
        await client.patch(
            f"{API}/workspace",
            json={"legal_name": "Synthetic Exports Private Limited"},
            headers=ws.headers(),
        )
    )
    await ok(
        await client.post(
            f"{API}/registrations", json={"type_code": "IEC", "number": IEC}, headers=ws.headers()
        ),
        201,
    )
    await _account(
        client,
        ws,
        {"label": "USD EEFC", "kind": "eefc", "currency": "USD", "country": "IN",
         "account_holder": "Synthetic Exports Pvt Ltd", "bank_name": "Synthetic Bank Ltd",
         "account_number": IN_ACCOUNT, "swift_bic": IN_SWIFT},
    )  # fmt: skip
    dubai = await ok(
        await client.post(
            f"{API}/entities",
            json={
                "code": "DXB",
                "legal_name": "Synthetic Trading FZE",
                "country": "AE",
                "base_currency": "AED",
                "registered_address": {
                    "line1": "Office 12, Free Zone Tower",
                    "city": "Dubai",
                    "country": "AE",
                },
            },
            headers=ws.headers(),
        ),
        201,
    )
    await _account(
        client,
        ws,
        {"label": "USD Dubai", "currency": "USD", "country": "AE", "entity_id": dubai["id"],
         "account_holder": "Synthetic Trading FZE", "bank_name": "Synthetic Gulf Bank",
         "iban": AE_IBAN, "swift_bic": "EBILAEADXXX"},
    )  # fmt: skip
    await ok(
        await client.put(
            f"{API}/entities/{dubai['id']}/numbering-series/proforma",
            json={"template": "DXB-PI-{seq:3}"},
            headers=ws.headers(),
        )
    )
    tag = uuid.uuid4().hex[:6]
    buyer = await party(client, ws, f"Synthetic Buyer {tag}", ["customer"], default_currency="USD")
    acetone = await product(client, ws, f"ACE-{tag}", "Acetone (synthetic)")
    body = {
        "customer_id": buyer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Jebel Ali",
        "lines": [line(acetone, "100", "2.0000")],
    }
    dubai_so = await ok(
        await client.post(SO, json={**body, "entity_id": dubai["id"]}, headers=ws.headers()), 201
    )
    india_so = await ok(
        await client.post(SO, json={**body, "incoterm_place": "Nhava Sheva"}, headers=ws.headers()),
        201,
    )

    number, dubai_pi = await _proforma_html(client, ws, dubai_so["id"])
    assert number == "DXB-PI-001"
    assert "Synthetic Trading FZE" in dubai_pi
    assert "Office 12, Free Zone Tower" in dubai_pi
    assert "EBILAEADXXX" in dubai_pi
    assert "Synthetic Gulf Bank" in dubai_pi
    assert "Synthetic Bank Ltd" not in dubai_pi
    assert f"IEC: {IEC}" not in dubai_pi

    number, india_pi = await _proforma_html(client, ws, india_so["id"])
    assert number.startswith("PI/")
    assert "Synthetic Exports Private Limited" in india_pi
    assert IN_ACCOUNT in india_pi
    assert f"IEC: {IEC}" in india_pi
    assert "EBILAEADXXX" not in india_pi
    assert "Synthetic Gulf Bank" not in india_pi


async def test_declarations_use_the_issuing_entitys_registrations(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Two Indian entities: the first holds an LUT, the second doesn't. The second's export
    invoice declares IGST paid; it never borrows the first's LUT (ADR 0124, 0130)."""
    first = (await ok(await client.get(f"{API}/entities", headers=ws.headers())))["items"][0]
    await ok(
        await client.post(
            f"{API}/registrations",
            json={
                "type_code": "LUT",
                "number": "AD270426001234X",
                "valid_to": "2099-03-31",
                "entity_id": first["id"],
            },
            headers=ws.headers(),
        ),
        201,
    )
    second = await ok(
        await client.post(
            f"{API}/entities",
            json={
                "code": "IN2",
                "legal_name": "Synthetic Second Exports Pvt Ltd",
                "country": "IN",
                "base_currency": "INR",
            },
            headers=ws.headers(),
        ),
        201,
    )
    # New records without a parent land in the default entity: make the second one the default.
    await ok(
        await client.patch(
            f"{API}/entities/{second['id']}",
            json={"is_default": True},
            headers={**ws.headers(), "If-Match": f'W/"{second["version"]}"'},
        )
    )
    w = await world(client, ws)
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    r = await client.get(f"{GENERATED}/{ci['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert "SUPPLY MEANT FOR EXPORT ON PAYMENT OF INTEGRATED TAX" in r.text
    assert "AD270426001234X" not in r.text
    assert "LETTER OF UNDERTAKING" not in r.text
