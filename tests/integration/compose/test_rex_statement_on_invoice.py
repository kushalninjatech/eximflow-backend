"""Statements on origin (REX) on the commercial invoice (#685, ADR 0713 "REX statements on
origin"): recorded as a self-certified certificate of origin, printed on the CI with the issuing
entity's REX number and the lines' criteria.

Synthetic parties, numbers and shipments only. The packs' real providers are registered (no
monkeypatching); assertions never pin the exact set of a pack's forms.
"""

from __future__ import annotations

import html as html_lib
import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.compose.support import GEN, GENERATED
from tests.integration.conftest import Workspace

API = "/api/v1"
SHIPMENTS = f"{API}/shipments"
IN_REX = "INREX0345679308EC001"
IN_REX_B = "INREX0987654321EC002"
DE_REX = "DEREX0123456789"
EU_GSP_TAIL = (
    "these products are of Indian preferential origin according to rules of origin of the "
    "Generalised System of Preferences of the European Union and that the origin criterion met is"
)


async def _ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


def _code(r: httpx.Response) -> str | None:
    return (r.json().get("details") or {}).get("code")


async def _rex(
    client: httpx.AsyncClient,
    ws: Workspace,
    number: str,
    *,
    entity_id: str | None = None,
    country: str | None = None,
) -> None:
    body: dict[str, Any] = {"type_code": "REX", "number": number}
    if entity_id is not None:
        body["entity_id"] = entity_id
    if country is not None:
        body["country"] = country
    await _ok(await client.post(f"{API}/registrations", json=body, headers=ws.headers()), 201)


async def _entity(client: httpx.AsyncClient, ws: Workspace, code: str, country: str) -> str:
    created = await _ok(
        await client.post(
            f"{API}/entities",
            json={
                "code": code,
                "legal_name": f"Synthetic {code} Trading {uuid.uuid4().hex[:6]}",
                "country": country,
                "base_currency": "EUR" if country == "DE" else "INR",
            },
            headers=ws.headers(),
        ),
        201,
    )
    return str(created["id"])


async def _shipment(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    origin: str = "IN",
    destination: str = "DE",
    pol: str = "INNSA",
    pod: str = "DEHAM",
    lines: int = 1,
    entity_id: str | None = None,
) -> tuple[str, list[dict[str, Any]], dict[str, str]]:
    """A synthetic shipment with valued lines: (shipment id, lines, headers to use for it)."""
    headers = {**ws.headers(), **({"X-Entity-Id": entity_id} if entity_id else {})}
    tag = uuid.uuid4().hex[:6]
    customer = await _ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": f"Synthetic Buyer {tag}",
                "roles": ["customer"],
                "country": destination,
            },
            headers=headers,
        ),
        201,
    )
    shipment = await _ok(
        await client.post(
            SHIPMENTS,
            json={
                "customer_id": customer["id"],
                "origin_country": origin,
                "destination_country": destination,
                "pol": pol,
                "pod": pod,
                "incoterm": "FOB",
                "incoterm_place": "Port of loading",
                "payment_method": "advance",
            },
            headers=headers,
        ),
        201,
    )
    sid = str(shipment["id"])
    rows = []
    for i, (description, hs) in enumerate(
        [("Synthetic fresh mangoes", "0804.50"), ("Synthetic cotton T-shirts", "6109.10")][:lines]
    ):
        rows.append(
            await _ok(
                await client.post(
                    f"{SHIPMENTS}/{sid}/lines",
                    json={
                        "description": description,
                        "hs_code": hs,
                        "quantity": str(100 + i),
                        "quantity_unit": "PCE",
                        "value_amount": "1000.00",
                        "value_currency": "USD",
                        "origin_country": origin,
                    },
                    headers=headers,
                ),
                201,
            )
        )
    return sid, rows, headers


def _statement(form_code: str, agreement: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "kind": "preferential",
        "form_code": form_code,
        "form_name": "Statement on origin",
        "agreement_code": agreement,
        "lines": lines,
    }


async def _ci_html(client: httpx.AsyncClient, sid: str, headers: dict[str, str]) -> str:
    gen = await _ok(
        await client.post(GEN, json={"type": "CI", "shipment_id": sid}, headers=headers),
        201,
    )
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=headers)
    assert r.status_code == 200, r.text
    return html_lib.unescape(r.text)


async def test_indian_exporter_statement_on_the_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _rex(client, ws, IN_REX.lower())
    sid, lines, headers = await _shipment(client, ws)
    # The REX statement is one of the forms offered for an IN -> DE shipment.
    r = await client.get(f"{SHIPMENTS}/{sid}/origin-forms", headers=headers)
    assert r.status_code == 200, r.text
    forms: list[dict[str, Any]] = r.json()
    rex = next(f for f in forms if f["code"] == "REX-EU")
    assert rex["self_certified"] is True
    assert {"P", "W"} <= set(rex["criteria"])
    cert = await _ok(
        await client.post(
            f"{SHIPMENTS}/{sid}/origin-certificates",
            json=_statement(
                "rex-eu", "EU-GSP", [{"shipment_line_id": lines[0]["id"], "origin_criterion": "P"}]
            ),
            headers=headers,
        ),
        201,
    )
    assert cert["form_code"] == "REX-EU"
    html = await _ci_html(client, sid, headers)
    assert "Statement on origin" in html
    assert f"(Number of Registered Exporter {IN_REX})" in html
    assert f"{EU_GSP_TAIL} P." in html


async def test_several_criteria_are_listed_per_item(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _rex(client, ws, IN_REX)
    sid, lines, headers = await _shipment(client, ws, lines=2)
    await _ok(
        await client.post(
            f"{SHIPMENTS}/{sid}/origin-certificates",
            json=_statement(
                "REX-EU",
                "EU-GSP",
                [
                    {"shipment_line_id": lines[1]["id"], "origin_criterion": "W 6109"},
                    {"shipment_line_id": lines[0]["id"], "origin_criterion": "P"},
                ],
            ),
            headers=headers,
        ),
        201,
    )
    first, second = lines[0]["line_no"], lines[1]["line_no"]
    html = await _ci_html(client, sid, headers)
    assert f"{EU_GSP_TAIL} item {first}: P; item {second}: W 6109." in html


async def test_eu_exporter_statement_on_the_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    berlin = await _entity(client, ws, "BER", "DE")
    await _rex(client, ws, DE_REX, entity_id=berlin, country="DE")
    sid, lines, headers = await _shipment(
        client, ws, origin="DE", destination="JP", pol="DEHAM", pod="JPTYO", entity_id=berlin
    )
    await _ok(
        await client.post(
            f"{SHIPMENTS}/{sid}/origin-certificates",
            json=_statement(
                "REX-JP",
                "EU-JP-EPA",
                [{"shipment_line_id": lines[0]["id"], "origin_criterion": "A"}],
            ),
            headers=headers,
        ),
        201,
    )
    html = await _ci_html(client, sid, headers)
    assert (
        f"The exporter of the products covered by this document (Exporter Reference Number "
        f"{DE_REX}) declares that, except where otherwise clearly indicated, these products are "
        "of European Union preferential origin. Origin criteria used: A"
    ) in html


async def test_eu_exporter_keeps_its_other_forms_for_japan(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The EU pack only adds REX-JP: a chamber certificate an EU exporter could record for Japan
    before is still accepted as named."""
    berlin = await _entity(client, ws, "BRL", "DE")
    sid, lines, headers = await _shipment(
        client, ws, origin="DE", destination="JP", pol="DEHAM", pod="JPTYO", entity_id=berlin
    )
    r = await client.get(f"{SHIPMENTS}/{sid}/origin-forms", headers=headers)
    assert r.status_code == 200, r.text
    assert "REX-JP" in [f["code"] for f in r.json()]
    cert = await _ok(
        await client.post(
            f"{SHIPMENTS}/{sid}/origin-certificates",
            json={
                "kind": "non_preferential",
                "form_code": "chamber_coo",
                "form_name": "Certificate of Origin (chamber of commerce)",
                "lines": [{"shipment_line_id": lines[0]["id"]}],
            },
            headers=headers,
        ),
        201,
    )
    assert (cert["form_code"], cert["form_name"]) == (
        "chamber_coo",
        "Certificate of Origin (chamber of commerce)",
    )
    assert (cert["exporting_country"], cert["importing_country"]) == ("DE", "JP")
    # It is no statement: nothing printed on the CI.
    assert "Statement on origin" not in await _ci_html(client, sid, headers)


async def test_statement_needs_a_rex_number(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid, lines, headers = await _shipment(client, ws)
    url = f"{SHIPMENTS}/{sid}/origin-certificates"
    body = _statement(
        "REX-EU", "EU-GSP", [{"shipment_line_id": lines[0]["id"], "origin_criterion": "P"}]
    )
    r = await client.post(url, json=body, headers=headers)
    assert r.status_code == 422, r.text
    assert _code(r) == "rex_number_required"
    assert r.json()["details"]["form_code"] == "REX-EU"
    # A certificate form (not self-certified) needs no REX number.
    r = await client.post(
        url,
        json={
            "kind": "non_preferential",
            "form_code": "IN-NONPREF",
            "form_name": "x",
            "lines": [{"shipment_line_id": lines[0]["id"]}],
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    # Switching that draft to the statement is refused the same way.
    cert = r.json()
    r = await client.patch(
        f"{url}/{cert['id']}",
        json={
            "kind": "preferential",
            "form_code": "REX-EU",
            "agreement_code": "EU-GSP",
            "lines": [{"shipment_line_id": lines[0]["id"], "origin_criterion": "P"}],
        },
        headers={**headers, "If-Match": f'W/"{cert["version"]}"'},
    )
    assert r.status_code == 422, r.text
    assert _code(r) == "rex_number_required"
    # With the number recorded it goes.
    await _rex(client, ws, IN_REX)
    assert (await client.post(url, json=body, headers=headers)).status_code == 201


async def test_statement_needs_criteria(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _rex(client, ws, IN_REX)
    sid, lines, headers = await _shipment(client, ws, lines=2)
    r = await client.post(
        f"{SHIPMENTS}/{sid}/origin-certificates",
        json=_statement(
            "REX-EU",
            "EU-GSP",
            [
                {"shipment_line_id": lines[0]["id"], "origin_criterion": "P"},
                {"shipment_line_id": lines[1]["id"]},
            ],
        ),
        headers=headers,
    )
    assert r.status_code == 422, r.text
    assert _code(r) == "origin_criterion_required"
    assert r.json()["details"]["line_no"] == lines[1]["line_no"]


async def test_cancelled_statement_is_not_printed(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _rex(client, ws, IN_REX)
    sid, lines, headers = await _shipment(client, ws)
    url = f"{SHIPMENTS}/{sid}/origin-certificates"
    cert = await _ok(
        await client.post(
            url,
            json=_statement(
                "REX-EU", "EU-GSP", [{"shipment_line_id": lines[0]["id"], "origin_criterion": "P"}]
            ),
            headers=headers,
        ),
        201,
    )
    assert IN_REX in await _ci_html(client, sid, headers)
    await _ok(
        await client.post(
            f"{url}/{cert['id']}/transitions",
            json={"to": "cancelled", "reason": "Shipped under another scheme"},
            headers={**headers, "If-Match": f'W/"{cert["version"]}"'},
        )
    )
    html = await _ci_html(client, sid, headers)
    assert "Statement on origin" not in html
    assert IN_REX not in html


async def test_the_shipments_entity_number_is_printed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entities = (await _ok(await client.get(f"{API}/entities", headers=ws.headers())))["items"]
    default = next(e for e in entities if e["is_default"])["id"]
    await _rex(client, ws, IN_REX, entity_id=default)
    surat = await _entity(client, ws, "SRT", "IN")
    await _rex(client, ws, IN_REX_B, entity_id=surat)
    for entity, mine, theirs in ((surat, IN_REX_B, IN_REX), (None, IN_REX, IN_REX_B)):
        sid, lines, headers = await _shipment(client, ws, entity_id=entity)
        await _ok(
            await client.post(
                f"{SHIPMENTS}/{sid}/origin-certificates",
                json=_statement(
                    "REX-EU",
                    "EU-GSP",
                    [{"shipment_line_id": lines[0]["id"], "origin_criterion": "P"}],
                ),
                headers=headers,
            ),
            201,
        )
        html = await _ci_html(client, sid, headers)
        assert f"(Number of Registered Exporter {mine})" in html
        assert theirs not in html


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _rex(client, ws, IN_REX)
    sid, lines, _ = await _shipment(client, ws)
    r = await client.post(
        f"{SHIPMENTS}/{sid}/origin-certificates",
        json=_statement(
            "REX-EU", "EU-GSP", [{"shipment_line_id": lines[0]["id"], "origin_criterion": "P"}]
        ),
        headers=other_ws.headers(),
    )
    assert r.status_code == 404, r.text


async def test_needs_documents_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _rex(client, ws, IN_REX)
    sid, lines, _ = await _shipment(client, ws)
    url = f"{SHIPMENTS}/{sid}/origin-certificates"
    body = _statement(
        "REX-EU", "EU-GSP", [{"shipment_line_id": lines[0]["id"], "origin_criterion": "P"}]
    )
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(url, json=body, headers=viewer)).status_code == 403
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.post(url, json=body, headers=ops)).status_code == 201
