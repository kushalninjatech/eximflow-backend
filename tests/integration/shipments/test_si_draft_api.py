"""Editable shipping instructions (SHP-13, ADR 0353): GET/PUT /shipments/{id}/shipping-instructions
on the real test database. Drafting and sending the SI document are in
`tests/integration/compose/test_si_prints_draft.py`."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    URL,
    add_booking,
    add_line,
    make_party,
    make_shipment,
)

NIL = "01936f1e-0000-7000-8000-000000000000"
CONSIGNEE = "TO THE ORDER OF SYNTHETIC BANK\nSYNTHETIC CITY"


def si_url(shipment_id: str) -> str:
    return f"{URL}/{shipment_id}/shipping-instructions"


async def prepared(client: httpx.AsyncClient, ws: Workspace, **overrides: Any) -> str:
    """A shipment with a cargo line, a container and a booking."""
    shipment = await make_shipment(
        client,
        ws,
        notify_text="SYNTHETIC NOTIFY LTD\n1 Quay Road",
        place_of_receipt="SYNTHETIC INLAND DEPOT",
        **overrides,
    )
    sid = str(shipment["id"])
    await add_line(client, ws, sid)
    await add_booking(client, ws, sid, booking_number="BKG-SYN-9")
    r = await client.post(
        f"{URL}/{sid}/containers",
        json={
            "container_number": "MSKU1234565",
            "size_type": "22G1",
            "seal_numbers": ["SL-1"],
            "tare_weight": "2200",
            "weight_unit": "KGM",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return sid


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as session:
        return list((await session.execute(text(statement), params)).all())


async def get_si(client: httpx.AsyncClient, ws: Workspace, sid: str) -> httpx.Response:
    return await client.get(si_url(sid), headers=ws.headers())


async def put_si(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    body: dict[str, Any],
    version: int | str | None,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    sent = dict(headers or ws.headers())
    if version is not None:
        sent["If-Match"] = version if isinstance(version, str) else f'W/"{version}"'
    return await client.put(si_url(sid), json=body, headers=sent)


async def test_ac1_first_get_from_master(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await prepared(client, ws)
    r = await get_si(client, ws, sid)
    assert r.status_code == 200, r.text
    assert r.headers["ETag"] == 'W/"1"'
    si = r.json()
    assert si["shipment_id"] == sid
    assert (si["version"], si["status"], si["edited_fields"], si["master_values"]) == (
        1,
        "draft",
        [],
        {},
    )
    assert si["consignee"].startswith("Synthetic Buyer GmbH")
    assert si["shipper"]
    assert si["notify"] == "SYNTHETIC NOTIFY LTD\n1 Quay Road"
    assert si["also_notify"] is None
    assert si["transport_document_type"] == "BL"
    assert si["freight_terms"] == "prepaid"  # CIF
    assert si["place_of_receipt"] == "SYNTHETIC INLAND DEPOT"
    assert (si["bl_form"], si["originals_count"], si["copies_count"]) == (None, None, None)
    assert (si["booking_number"], si["vessel_name"], si["voyage_no"]) == (
        "BKG-SYN-9",
        "SYNTHETIC STAR",
        "612W",
    )
    assert si["port_of_loading"]
    assert si["port_of_discharge"]
    assert [c["line_no"] for c in si["cargo"]] == [1]
    cargo = si["cargo"][0]
    assert cargo["description"] == "Synthetic resin, 25 kg bags"
    assert (cargo["packages_count"], cargo["package_type"]) == (800, "BG")
    assert cargo["gross_weight"] == "20400.0000"
    assert cargo["line_id"]
    box = si["containers"][0]
    assert (box["container_number"], box["size_type"], box["seal_numbers"]) == (
        "MSKU1234565",
        "22G1",
        ["SL-1"],
    )
    assert box["container_id"]
    for key in ("document_id", "drafted_version", "generated_document_id", "doc_number"):
        assert si[key] is None
    assert si["sent_message_id"] is None
    assert si["sent_at"] is None
    # Reading again changes nothing: still one draft at version 1.
    again = (await get_si(client, ws, sid)).json()
    assert again["version"] == 1
    assert again["updated_at"] == si["updated_at"]


async def test_ac2_edits_and_reset(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await prepared(client, ws)
    first = (await get_si(client, ws, sid)).json()
    master_consignee = first["consignee"]
    r = await put_si(client, ws, sid, {"consignee": CONSIGNEE, "originals_count": 3}, 1)
    assert r.status_code == 200, r.text
    assert r.headers["ETag"] == 'W/"2"'
    si = r.json()
    assert si["version"] == 2
    assert si["status"] == "draft"
    assert si["edited_fields"] == ["consignee", "originals_count"]
    assert si["master_values"] == {"consignee": master_consignee, "originals_count": None}
    assert (si["consignee"], si["originals_count"]) == (CONSIGNEE, 3)
    assert (await get_si(client, ws, sid)).json() == si
    # A value equal to master data removes the edit; null on a field master leaves empty too.
    r = await put_si(client, ws, sid, {"consignee": master_consignee}, 2)
    assert r.status_code == 200, r.text
    assert r.json()["edited_fields"] == ["originals_count"]
    assert r.json()["consignee"] == master_consignee
    assert r.json()["version"] == 3
    r = await put_si(client, ws, sid, {"originals_count": None}, 3)
    assert r.json()["edited_fields"] == []
    assert r.json()["master_values"] == {}
    assert r.json()["version"] == 4
    # Nothing changes, nothing is bumped.
    r = await put_si(client, ws, sid, {"originals_count": None, "consignee": master_consignee}, 4)
    assert r.status_code == 200
    assert r.json()["version"] == 4
    assert r.headers["ETag"] == 'W/"4"'
    # null clears an optional field that master data fills: an explicit edit.
    r = await put_si(client, ws, sid, {"notify": None, "place_of_receipt": None}, 4)
    si = r.json()
    assert si["edited_fields"] == ["notify", "place_of_receipt"]
    assert (si["notify"], si["place_of_receipt"]) == (None, None)
    assert si["master_values"] == {
        "notify": "SYNTHETIC NOTIFY LTD\n1 Quay Road",
        "place_of_receipt": "SYNTHETIC INLAND DEPOT",
    }


async def test_edits_are_normalised_and_audited(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await prepared(client, ws)
    await get_si(client, ws, sid)
    body = {
        "consignee": "  TO ORDER  \r\n\r\n BANK ",
        "freight_terms": "collect",
        "bl_form": "order",
        "lc_clauses": "CLAUSE 1\n\nCLAUSE 2",
    }
    r = await put_si(client, ws, sid, body, 1)
    si = r.json()
    assert si["consignee"] == "TO ORDER\nBANK"
    assert si["lc_clauses"] == "CLAUSE 1\n\nCLAUSE 2"
    assert si["freight_terms"] == "collect"
    assert si["master_values"]["freight_terms"] == "prepaid"
    audit = await client.get(
        "/api/v1/audit",
        params={"subject_type": "shipment", "subject_id": sid},
        headers=ws.headers(),
    )
    assert audit.status_code == 200, audit.text
    entry = next(e for e in audit.json()["items"] if "freight_terms" in e["changes"])
    assert entry["action"] == "update"
    assert entry["changes"]["freight_terms"] == {"from": "prepaid", "to": "collect"}
    assert entry["changes"]["consignee"]["to"] == "TO ORDER\nBANK"
    assert set(entry["changes"]) == {"consignee", "freight_terms", "bl_form", "lc_clauses"}
    assert "Shipping instructions changed" in entry["summary"]
    events = await sql(
        ws,
        "SELECT type, payload FROM domain_events WHERE subject_id = :i AND type = :t",
        i=uuid.UUID(sid),
        t="shipment.si_updated",
    )
    assert len(events) == 1
    assert events[0][1]["version"] == 2
    assert events[0][1]["fields"] == ["consignee", "bl_form", "freight_terms", "lc_clauses"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"originals_count": -1}, "originals_count"),
        ({"originals_count": 10}, "originals_count"),
        ({"copies_count": 99}, "copies_count"),
        ({"consignee": "   "}, "consignee"),
        ({"shipper": None}, "shipper"),
        ({"transport_document_type": None}, "transport_document_type"),
        ({"freight_payable_at": "a\nb"}, "freight_payable_at"),
        ({"place_of_delivery": "x" * 201}, "place_of_delivery"),
        ({"special_instructions": "x" * 2001}, "special_instructions"),
    ],
)
async def test_ac5_validation(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any], field: str
) -> None:
    sid = await prepared(client, ws)
    await get_si(client, ws, sid)
    r = await put_si(client, ws, sid, body, 1)
    assert r.status_code == 422, r.text
    assert r.json()["details"] == {"code": "si_field_invalid", "field": field}
    # Nothing was stored.
    assert (await get_si(client, ws, sid)).json()["version"] == 1


async def test_ac5_unknown_fields_and_values_are_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await prepared(client, ws)
    await get_si(client, ws, sid)
    for body in (
        {"vessel_name": "OTHER"},  # master data, not editable here
        {"cargo": []},
        {"booking_number": "X"},
        {"bl_form": "bearer"},
        {"freight_terms": "free"},
        {"originals_count": "three"},
    ):
        r = await put_si(client, ws, sid, body, 1)
        assert r.status_code == 422, (body, r.text)
    assert (await get_si(client, ws, sid)).json()["version"] == 1


async def test_ac6_concurrency_tenant_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = await prepared(client, ws)
    await get_si(client, ws, sid)
    assert (await put_si(client, ws, sid, {"originals_count": 1}, None)).status_code == 428
    assert (await put_si(client, ws, sid, {"originals_count": 1}, "garbage")).status_code == 412
    ok = await put_si(client, ws, sid, {"originals_count": 1}, 1)
    assert ok.status_code == 200
    stale = await put_si(client, ws, sid, {"originals_count": 2}, 1)
    assert stale.status_code == 412
    assert stale.json()["details"]["current_version"] == 2
    assert (await get_si(client, ws, sid)).json()["originals_count"] == 1
    # A viewer reads but can't write; a member of another workspace sees nothing.
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(si_url(sid), headers=viewer)).status_code == 200
    assert (
        await put_si(client, ws, sid, {"originals_count": 2}, 2, headers=viewer)
    ).status_code == 403
    assert (await get_si(client, other_ws, sid)).status_code == 404
    assert (await put_si(client, other_ws, sid, {"originals_count": 2}, 2)).status_code == 404
    assert (await client.get(si_url(NIL), headers=ws.headers())).status_code == 404
    assert (await put_si(client, ws, NIL, {"originals_count": 2}, 1)).status_code == 404
    # Master values are built like the SI document's (documented 409 `no_lines` on the endpoint).
    bare = await make_shipment(client, ws, await make_party(client, ws, name="Synthetic Bare Ltd"))
    r = await get_si(client, ws, str(bare["id"]))
    assert r.status_code == 409


async def test_two_first_reads_at_once_end_with_one_draft(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    import asyncio

    sid = await prepared(client, ws)
    first, second = await asyncio.gather(get_si(client, ws, sid), get_si(client, ws, sid))
    assert first.status_code == second.status_code == 200
    assert first.json()["version"] == second.json()["version"] == 1
