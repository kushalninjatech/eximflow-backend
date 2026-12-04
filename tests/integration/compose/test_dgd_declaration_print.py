"""The DGD prints the shipment's DG declaration, needs a complete one, makes it final, and a
change with a reason returns it to draft for a revision in the same lineage (SHP-20, ADR 0352)."""

from __future__ import annotations

import html as html_lib
from typing import Any

import httpx

from tests.integration.compose.support import GEN, GENERATED, generate, get, world
from tests.integration.conftest import Workspace

URL = "/api/v1/shipments"
NOS = {
    "un_number": "1993",
    "proper_shipping_name": "FLAMMABLE LIQUID, N.O.S.",
    "imdg_class": "3",
    "packing_group": "III",
    "flash_point_c": "35",
    "ems": "F-E, S-E",
}
HEADER = {
    "emergency_contact_name": "Synthetic Safety Desk",
    "emergency_contact_phone": "+10000000000",
    "signatory_name": "A. Person",
    "signatory_position": "DG officer",
    "place_of_signing": "Synthetic City",
    "packing_certificate_name": "B. Packer",
    "additional_information": "Keep away from heat",
}


async def dg_world(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    """The drafting world with its product made an n.o.s. dangerous good: (shipment, line)."""
    w = await world(client, ws)
    r = await client.put(
        f"/api/v1/products/{w.product}/dangerous-goods", json=NOS, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    return str(w.shipment["id"]), str(w.lines[0]["id"])


async def declaration(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    return dict(await get(client, ws, f"{URL}/{sid}/dg-declaration"))


async def put_dg(
    client: httpx.AsyncClient, ws: Workspace, sid: str, body: dict[str, Any], version: int
) -> httpx.Response:
    return await client.put(
        f"{URL}/{sid}/dg-declaration",
        json=body,
        headers={**ws.headers(), "If-Match": f'W/"{version}"'},
    )


async def html_of(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> str:
    r = await client.get(f"{GENERATED}/{generated_id}/html", headers=ws.headers())
    assert r.status_code == 200
    return html_lib.unescape(r.text)


async def complete(client: httpx.AsyncClient, ws: Workspace, sid: str, line: str) -> int:
    version = (await declaration(client, ws, sid))["version"]
    body = {
        **HEADER,
        "lines": [
            {
                "line_id": line,
                "technical_name": "ethyl acetate",
                "limited_quantity": True,
                "net_quantity": "15800",
                "net_quantity_unit": "KGM",
            }
        ],
    }
    r = await put_dg(client, ws, sid, body, version)
    assert r.status_code == 200, r.text
    assert r.json()["missing"] == []
    return int(r.json()["version"])


async def test_ac4_dgd_prints_declaration(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid, line = await dg_world(client, ws)
    # Never opened: incomplete.
    r = await client.post(GEN, json={"type": "DGD", "shipment_id": sid}, headers=ws.headers())
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "dg_declaration_incomplete"
    assert r.json()["details"]["missing"] == [
        "emergency_contact_name",
        "emergency_contact_phone",
        "signatory_name",
        "place_of_signing",
        "lines.1.technical_name",
    ]
    # Header filled in but the n.o.s. line has no technical name yet: still refused.
    r = await put_dg(client, ws, sid, HEADER, 1)
    assert r.status_code == 200, r.text
    r = await client.post(GEN, json={"type": "DGD", "shipment_id": sid}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["lines.1.technical_name"]
    listed = await get(client, ws, f"{GENERATED}?shipment_id={sid}&type=DGD")
    assert listed["items"] == []

    version = await complete(client, ws, sid, line)
    gen = await generate(client, ws, "DGD", shipment_id=sid)
    assert gen["document_type_code"] == "DGD"
    html = await html_of(client, ws, gen["id"])
    for needle in (
        "FLAMMABLE LIQUID, N.O.S. (ethyl acetate)",
        "<th>Limited qty</th>",
        "<td>Yes</td>",
        "15800 KGM",
        "MSKU1234565",
        "24-hour emergency contact",
        "Synthetic Safety Desk",
        "+10000000000",
        "Keep away from heat",
        "CONTAINER/VEHICLE PACKING CERTIFICATE",
        "B. Packer",
        "SHIPPER'S DECLARATION",
        "A. Person",
        "DG officer",
        f"Synthetic City, {gen['doc_date']}",
    ):
        assert needle in html, needle

    final = await declaration(client, ws, sid)
    assert final["status"] == "final"
    assert final["version"] == version + 1
    assert (final["document_id"], final["generated_document_id"]) == (
        gen["document_id"],
        gen["id"],
    )
    assert final["doc_number"] == gen["doc_number"]
    assert final["finalized_at"] is not None
    assert final["signed_at"] is not None
    assert final["approval_id"] is None
    # Generating again with nothing changed returns the same document; still final, no bump.
    again = await generate(client, ws, "DGD", shipment_id=sid)
    assert again["id"] == gen["id"]
    assert (await declaration(client, ws, sid))["version"] == final["version"]


async def test_ac5_revision_rule(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid, line = await dg_world(client, ws)
    await complete(client, ws, sid, line)
    first = await generate(client, ws, "DGD", shipment_id=sid)
    final = await declaration(client, ws, sid)
    v = final["version"]
    change = {"emergency_contact_phone": "+10000000001"}

    # A final declaration needs a reason, checked before the version (an old ETag gets the 422).
    for version in (v, v - 1):
        r = await put_dg(client, ws, sid, change, version)
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == "revision_reason_required"
    r = await put_dg(client, ws, sid, {**change, "revision_reason": " abc "}, v)
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "revision_reason_required"
    assert (await declaration(client, ws, sid))["status"] == "final"
    # With a reason but a stale version: 412.
    r = await put_dg(client, ws, sid, {**change, "revision_reason": "New desk number"}, v - 1)
    assert r.status_code == 412

    r = await put_dg(client, ws, sid, {**change, "revision_reason": "New desk number"}, v)
    assert r.status_code == 200, r.text
    reopened = r.json()
    assert (reopened["status"], reopened["version"]) == ("draft", v + 1)
    assert reopened["emergency_contact_phone"] == "+10000000001"
    assert reopened["finalized_at"] is None
    assert reopened["document_id"] == first["document_id"]  # the last DGD, kept for reference
    audit = await client.get(
        "/api/v1/audit",
        params={"subject_type": "shipment", "subject_id": sid},
        headers=ws.headers(),
    )
    entry = next(e for e in audit.json()["items"] if "New desk number" in e["summary"])
    assert entry["changes"]["status"] == {"from": "final", "to": "draft"}
    assert entry["changes"]["emergency_contact_phone"]["to"] == "+10000000001"

    # The next DGD is a revision of the same document: same lineage and number, version 2.
    second = await generate(client, ws, "DGD", shipment_id=sid)
    assert second["id"] != first["id"]
    assert second["lineage_id"] == first["lineage_id"]
    assert second["doc_number"] == first["doc_number"]
    assert second["document_version"] == 2
    assert "+10000000001" in await html_of(client, ws, second["id"])
    refinal = await declaration(client, ws, sid)
    assert refinal["status"] == "final"
    assert refinal["document_id"] == second["document_id"]
    assert refinal["generated_document_id"] == second["id"]
    old = await get(client, ws, f"{GENERATED}/{first['id']}")
    assert old["status"] == "superseded"


async def test_dgd_for_a_shipment_without_dg_goods_is_still_no_dg(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = str(w.shipment["id"])
    r = await client.post(GEN, json={"type": "DGD", "shipment_id": sid}, headers=ws.headers())
    assert r.status_code == 409
    assert (r.json().get("details") or {}).get("code") != "dg_declaration_incomplete"
    # The declaration screen says the same thing in its own words.
    r = await client.get(f"{URL}/{sid}/dg-declaration", headers=ws.headers())
    assert r.json()["details"]["code"] == "no_dg_lines"


async def test_reprint_of_a_final_declaration_audits_from_final(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A final declaration printed again because the product's DG data changed: the audit
    records final -> final, never draft -> final."""
    sid, line = await dg_world(client, ws)
    await complete(client, ws, sid, line)
    first = await generate(client, ws, "DGD", shipment_id=sid)
    product = (await get(client, ws, f"{URL}/{sid}/dg-declaration"))["lines"][0]["product_id"]
    r = await client.put(
        f"/api/v1/products/{product}/dangerous-goods",
        json={**NOS, "ems": "F-E, S-D"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    second = await generate(client, ws, "DGD", shipment_id=sid)
    assert second["id"] != first["id"]
    assert "F-E, S-D" in await html_of(client, ws, second["id"])
    assert (await declaration(client, ws, sid))["generated_document_id"] == second["id"]

    audit = await client.get(
        "/api/v1/audit",
        params={"subject_type": "shipment", "subject_id": sid},
        headers=ws.headers(),
    )
    assert audit.status_code == 200, audit.text
    finals = [
        e["changes"]["status"]
        for e in audit.json()["items"]
        if e["summary"].startswith("DG declaration final with")
    ]
    assert sorted(finals, key=lambda c: str(c["from"])) == [
        {"from": "draft", "to": "final"},
        {"from": "final", "to": "final"},
    ]
