"""India's certificate-of-origin forms through the API (#645, ADR 0713; DOC-14).

Synthetic parties and shipments only. The India pack's real provider is registered (no
monkeypatching of providers here); assertions never pin the exact set of India's forms.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import assign, create_role, member_id

SHIPMENTS = "/api/v1/shipments"


async def _post(
    client: httpx.AsyncClient, ws: Workspace, url: str, body: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(url, json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    return dict(r.json())


async def _world(
    client: httpx.AsyncClient, ws: Workspace, destination: str, pod: str
) -> tuple[str, str, str]:
    """A synthetic IN -> `destination` shipment with one line: (shipment id, line id, certifier)."""
    tag = uuid.uuid4().hex[:6]
    customer = await _post(
        client,
        ws,
        "/api/v1/parties",
        {"legal_name": f"Synthetic Buyer {tag}", "roles": ["customer"], "country": destination},
    )
    certifier = await _post(
        client,
        ws,
        "/api/v1/parties",
        {
            "legal_name": f"Synthetic Inspection Agency {tag}",
            "roles": ["certifying_body"],
            "country": "IN",
        },
    )
    shipment = await _post(
        client,
        ws,
        SHIPMENTS,
        {
            "customer_id": customer["id"],
            "origin_country": "IN",
            "destination_country": destination,
            "pol": "INNSA",
            "pod": pod,
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_method": "advance",
        },
    )
    line = await _post(
        client,
        ws,
        f"{SHIPMENTS}/{shipment['id']}/lines",
        {
            "description": "Synthetic cotton towels",
            "hs_code": "6302.60",
            "quantity": "100",
            "quantity_unit": "PCE",
            "origin_country": "IN",
        },
    )
    return str(shipment["id"]), str(line["id"]), str(certifier["id"])


def _error_code(r: httpx.Response) -> str | None:
    return (r.json().get("details") or {}).get("code")


async def test_forms_for_a_korean_shipment(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid, _, _ = await _world(client, ws, "KR", "KRPUS")
    r = await client.get(f"{SHIPMENTS}/{sid}/origin-forms", headers=ws.headers())
    assert r.status_code == 200, r.text
    listed = r.json()
    codes = [f["code"] for f in listed]
    assert codes[0] == "IN-NONPREF"
    assert codes.index("IN-KR-CEPA") < codes.index("APTA")
    korea = next(f for f in listed if f["code"] == "IN-KR-CEPA")
    assert korea["kind"] == "preferential"
    assert korea["agreement_code"] == "IN-KR-CEPA"
    assert korea["verified"] is False
    assert korea["self_certified"] is False
    assert {"WO", "CTH"} <= set(korea["criteria"])
    nonpref = listed[0]
    assert nonpref["criteria"] == []
    assert nonpref["self_certified"] is False
    assert nonpref["agreement_code"] is None


async def test_a_listed_form_is_stored_with_the_packs_name(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, line, certifier = await _world(client, ws, "VN", "VNSGN")
    r = await client.post(
        f"{SHIPMENTS}/{sid}/origin-certificates",
        json={
            "kind": "preferential",
            "form_code": "form-ai",
            "form_name": "Our own words for it",
            "agreement_code": "ASEAN-IN-TIG",
            "issuing_body_party_id": certifier,
            "lines": [{"shipment_line_id": line, "origin_criterion": "WO"}],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    cert = r.json()
    assert cert["form_code"] == "FORM-AI"
    assert cert["form_name"] == "Certificate of origin Form AI, ASEAN-India FTA"
    assert cert["agreement_code"] == "ASEAN-IN-TIG"
    assert (cert["exporting_country"], cert["importing_country"]) == ("IN", "VN")


async def test_an_unlisted_form_is_refused_for_india(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, line, certifier = await _world(client, ws, "VN", "VNSGN")
    url = f"{SHIPMENTS}/{sid}/origin-certificates"
    r = await client.post(
        url,
        json={
            "kind": "non_preferential",
            "form_code": "chamber_coo",
            "form_name": "Certificate of Origin (chamber of commerce)",
            "issuing_body_party_id": certifier,
            "lines": [{"shipment_line_id": line}],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 422, r.text
    assert _error_code(r) == "form_unknown"
    # A listed form under the wrong agreement isn't one of them either.
    r = await client.post(
        url,
        json={
            "kind": "preferential",
            "form_code": "FORM-AI",
            "form_name": "Form AI",
            "agreement_code": "SAFTA",
            "issuing_body_party_id": certifier,
            "lines": [{"shipment_line_id": line, "origin_criterion": "WO"}],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 422, r.text
    assert _error_code(r) == "form_unknown"
    # The listed non-preferential form goes.
    r = await client.post(
        url,
        json={
            "kind": "non_preferential",
            "form_code": "IN-NONPREF",
            "form_name": "x",
            "issuing_body_party_id": certifier,
            "lines": [{"shipment_line_id": line}],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    assert r.json()["form_name"] == "Certificate of origin (non-preferential)"


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid, _, _ = await _world(client, ws, "KR", "KRPUS")
    r = await client.get(f"{SHIPMENTS}/{sid}/origin-forms", headers=other_ws.headers())
    assert r.status_code == 404


async def test_needs_trade_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid, _, _ = await _world(client, ws, "KR", "KRPUS")
    url = f"{SHIPMENTS}/{sid}/origin-forms"
    headers = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(url, headers=headers)).status_code == 200
    role = await create_role(
        client,
        ws,
        {"name": f"Master data only {uuid.uuid4().hex[:6]}", "permissions": ["master:read"]},
    )
    assigned = await assign(client, ws, await member_id(client, ws, headers), role["id"])
    assert assigned.status_code == 200, assigned.text
    assert (await client.get(url, headers=headers)).status_code == 403
