"""The SI document prints the shipment's shipping instructions draft, and drafting and sending it
move the draft's status (SHP-13, ADR 0353)."""

from __future__ import annotations

import html as html_lib
from typing import Any

import httpx

from tests.integration.compose.support import GENERATED, World, generate, get, world
from tests.integration.conftest import Workspace

URL = "/api/v1/shipments"
EDITS: dict[str, Any] = {
    "shipper": "SYNTHETIC SHIPPER LTD\n1 Example Road\nSYNTHETIC CITY",
    "consignee": "TO THE ORDER OF SYNTHETIC BANK AG\nSYNTHETIC CITY",
    "notify": "SYNTHETIC NOTIFY GMBH\nKAI 1",
    "also_notify": "SYNTHETIC ALSO NOTIFY LLC\nPIER 9",
    "transport_document_type": "AWB",
    "bl_form": "order",
    "originals_count": 3,
    "copies_count": 2,
    "freight_terms": "prepaid",
    "freight_payable_at": "ORIGIN NHAVA SHEVA",
    "place_of_receipt": "SYNTHETIC INLAND DEPOT",
    "place_of_delivery": "SYNTHETIC DOOR",
    "shipping_marks": "SYN/HAM/1-100\nMADE IN INDIA",
    "lc_clauses": "FREIGHT PREPAID AS PER LC\nNO CLEAN ON BOARD STAMP",
    "special_instructions": "RELEASE AGAINST TELEX ONLY",
}


async def si_of(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    return dict(await get(client, ws, f"{URL}/{sid}/shipping-instructions"))


async def put_si(
    client: httpx.AsyncClient, ws: Workspace, sid: str, body: dict[str, Any], version: int
) -> dict[str, Any]:
    r = await client.put(
        f"{URL}/{sid}/shipping-instructions",
        json=body,
        headers={**ws.headers(), "If-Match": f'W/"{version}"'},
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


async def html_of(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> str:
    r = await client.get(f"{GENERATED}/{generated_id}/html", headers=ws.headers())
    assert r.status_code == 200
    return html_lib.unescape(r.text)


async def test_an_si_with_no_edits_prints_no_particulars(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    gen = await generate(client, ws, "SI", shipment_id=sid)
    html = await html_of(client, ws, gen["id"])
    for absent in ("B/L particulars", "Also notify", "Originals", "Freight payable at"):
        assert absent not in html
    assert "<th>Freight</th><td>Collect</td>" in html  # FOB, derived from the incoterm
    # Drafting created the draft: drafted from version 1, nothing edited.
    si = await si_of(client, ws, sid)
    assert (si["status"], si["version"], si["drafted_version"]) == ("drafted", 1, 1)
    assert si["edited_fields"] == []
    assert (si["document_id"], si["generated_document_id"]) == (gen["document_id"], gen["id"])
    assert si["doc_number"] == gen["doc_number"]


async def test_ac3_document_prints_edits_and_status(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    first = await si_of(client, ws, sid)
    assert first["status"] == "draft"
    edited = await put_si(client, ws, sid, EDITS, 1)
    # Only what differs from master data is stored (FOB derives collect; prepaid is an edit).
    assert set(edited["edited_fields"]) == set(EDITS)
    assert (edited["version"], edited["status"]) == (2, "draft")

    gen = await generate(client, ws, "SI", shipment_id=sid)
    html = await html_of(client, ws, gen["id"])
    for needle in (
        "SYNTHETIC SHIPPER LTD<br>1 Example Road<br>SYNTHETIC CITY",
        "TO THE ORDER OF SYNTHETIC BANK AG<br>SYNTHETIC CITY",
        "SYNTHETIC NOTIFY GMBH<br>KAI 1",
        "SYNTHETIC ALSO NOTIFY LLC<br>PIER 9",
        "B/L particulars",
        "Air waybill",
        "To order (negotiable)",
        "<th>Originals</th><td>3</td>",
        "<th>Copies</th><td>2</td>",
        "ORIGIN NHAVA SHEVA",
        "SYNTHETIC INLAND DEPOT",
        "SYNTHETIC DOOR",
        "SYN/HAM/1-100<br>MADE IN INDIA",
        "FREIGHT PREPAID AS PER LC<br>NO CLEAN ON BOARD STAMP",
        "RELEASE AGAINST TELEX ONLY",
        "<th>Freight</th><td>Prepaid</td>",
    ):
        assert needle in html, needle
    # Cargo and containers still come from the shipment.
    assert "RSC/HAM/1-100" in html
    assert "MSKU1234565" in html

    drafted = await si_of(client, ws, sid)
    assert drafted["status"] == "drafted"
    assert drafted["drafted_version"] == drafted["version"] == 2
    assert drafted["document_id"] == gen["document_id"]
    assert drafted["generated_document_id"] == gen["id"]
    assert drafted["doc_number"] == gen["doc_number"]
    assert drafted["sent_message_id"] is None

    again = await put_si(client, ws, sid, {"originals_count": 2}, 2)
    assert (again["status"], again["version"]) == ("draft", 3)
    assert again["drafted_version"] == 2
    assert again["document_id"] == gen["document_id"]


async def test_the_document_check_still_runs_on_an_edited_si(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await si_of(client, ws, sid)
    await put_si(client, ws, sid, {"consignee": "TO ORDER\nSYNTHETIC BANK"}, 1)
    gen = await generate(client, ws, "SI", shipment_id=sid)
    assert gen["document_type_code"] == "SI"
    assert "TO ORDER<br>SYNTHETIC BANK" in await html_of(client, ws, gen["id"])


async def send(client: httpx.AsyncClient, ws: Workspace, w: World, **kw: Any) -> dict[str, Any]:
    r = await client.post(
        f"{URL}/{w.shipment['id']}/send-shipping-instructions",
        json={"confirm_first_contact": True, **kw},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_ac4_send_marks_sent(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await si_of(client, ws, sid)
    await put_si(client, ws, sid, {"consignee": "TO ORDER\nSYNTHETIC BANK"}, 1)
    gen = await generate(client, ws, "SI", shipment_id=sid)
    assert (await si_of(client, ws, sid))["status"] == "drafted"

    message = await send(client, ws, w)
    sent = await si_of(client, ws, sid)
    assert sent["status"] == "sent"
    assert sent["sent_message_id"] == message["id"]
    assert sent["sent_at"] is not None
    assert sent["document_id"] == gen["document_id"]
    assert sent["version"] == sent["drafted_version"] == 2

    # A change after sending makes it a draft again: the next send is a new message.
    changed = await put_si(client, ws, sid, {"special_instructions": "SWITCH B/L"}, 2)
    assert changed["status"] == "draft"
    assert changed["sent_message_id"] == message["id"]
    regenerated = await generate(client, ws, "SI", shipment_id=sid)
    after = await si_of(client, ws, sid)
    assert after["status"] == "drafted"
    assert after["sent_message_id"] is None
    assert after["sent_at"] is None
    assert after["generated_document_id"] == regenerated["id"]
    second = await send(client, ws, w)
    final = await si_of(client, ws, sid)
    assert final["status"] == "sent"
    assert final["sent_message_id"] == second["id"] != message["id"]


async def test_sending_a_generated_si_marks_it_sent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await generate(client, ws, "SI", shipment_id=sid)
    message = await send(client, ws, w)
    assert message["approval_id"]
    assert (await si_of(client, ws, sid))["status"] == "sent"


async def test_generating_again_with_no_change_keeps_the_sent_state(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await generate(client, ws, "SI", shipment_id=sid)
    message = await send(client, ws, w)
    assert (await si_of(client, ws, sid))["status"] == "sent"
    # Nothing changed: the same document comes back, and it was already sent.
    await generate(client, ws, "SI", shipment_id=sid)
    after = await si_of(client, ws, sid)
    assert after["status"] == "sent"
    assert after["sent_message_id"] == message["id"]
    assert after["sent_at"] is not None
