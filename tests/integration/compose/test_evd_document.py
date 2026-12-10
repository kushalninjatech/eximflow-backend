"""The export value declaration (EVD), India's pack document, as a generated document (#679,
ADR 0710, screens DOC-03 / DOC-04 / TPL-01). Synthetic data."""

from __future__ import annotations

import html as html_lib
import re
import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from app.db.session import tenant_session
from app.models.customs import CustomsDeclaration
from app.packs.compose_forms import pack_document
from tests.access_support import IEC
from tests.integration.compose.support import GEN, GENERATED, TEMPLATES, generate, get, world
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.documents.conftest import ctx_for

API = "/api/v1"
DOCS = f"{API}/documents"


async def html_of(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> str:
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return html_lib.unescape(r.text)


async def shipping_bill(
    ws: Workspace, shipment_id: str, *, number: str | None, status: str = "filed"
) -> None:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        s.add(
            CustomsDeclaration(
                tenant_id=ws.tenant_id,
                shipment_id=uuid.UUID(shipment_id),
                country="IN",
                type_code="SB",
                trade_direction="export",
                status=status,
                status_since=datetime(2026, 12, 3, tzinfo=UTC),
                number=number,
                declaration_date=date(2026, 12, 3) if number else None,
                customs_office="INNSA1",
                base_currency="INR",
            )
        )


def rows_of(html: str) -> list[str]:
    return re.findall(r"<tr>.*?</tr>", html, re.S)


async def test_evd_from_an_indian_shipment(client: httpx.AsyncClient, ws: Workspace) -> None:
    evd = pack_document("IN", "EVD")
    assert evd is not None
    assert evd.declaration
    r = await client.post(
        f"{API}/registrations", json={"type_code": "IEC", "number": IEC}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    w = await world(client, ws)
    sid = w.shipment["id"]
    ci = await generate(client, ws, "CI", shipment_id=sid)
    await shipping_bill(ws, sid, number="7654321")
    gen = await generate(client, ws, "EVD", shipment_id=sid)
    assert gen["document_type_code"] == "EVD"
    assert gen["document_type_name"] == "Export value declaration"
    assert re.fullmatch(r"EVD/[^/]+/0001", gen["doc_number"]), gen["doc_number"]
    assert gen["template_ref"].startswith("builtin:EVD:")
    html = await html_of(client, ws, gen)
    assert evd.title in html
    positions = [html.index(row.label) for row in evd.rows]
    assert positions == sorted(positions)  # every row, in the form's order
    for line in evd.declaration.splitlines():
        assert line in html
    rows = rows_of(html)

    def row(label: str) -> str:
        return next(r for r in rows if label in r)

    assert ci["doc_number"] in row("Invoice No. & Date")
    assert "7654321, 2026-12-03" in row("Shipping Bill No. & Date")
    assert "30% advance, 70% against BL copy" in row("Terms of Payment")
    assert "FOB Nhava Sheva" in row("Terms of Delivery")
    assert IEC in html  # the exporter's registrations print with its name and address
    data = (await get(client, ws, f"{DOCS}/{gen['document_id']}/data"))["data"]
    form = data["master"]["pack_form"]
    assert form["verified"] is False
    assert [r["label"] for r in form["rows"]] == [r.label for r in evd.rows]
    blank = [r for r in form["rows"] if r["key"] is None]
    assert blank
    assert all(r["value"] is None for r in blank)
    # The CI and other documents carry no pack form.
    ci_data = (await get(client, ws, f"{DOCS}/{ci['document_id']}/data"))["data"]
    assert ci_data["master"]["pack_form"] is None


async def test_evd_without_a_numbered_shipping_bill_leaves_it_blank(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await shipping_bill(ws, sid, number=None, status="draft")
    gen = await generate(client, ws, "EVD", shipment_id=sid)
    data = (await get(client, ws, f"{DOCS}/{gen['document_id']}/data"))["data"]
    first = next(
        r
        for r in data["master"]["pack_form"]["rows"]
        if r["key"] == "shipping_bill.number_and_date"
    )
    assert first["value"] is None


@pytest.mark.parametrize(("country", "currency"), [("DE", "EUR"), ("AE", "AED")])
async def test_evd_is_not_offered_outside_india(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, country: str, currency: str
) -> None:
    ws = await make_workspace(country=country, currency=currency)
    w = await world(client, ws)
    body = {"type": "EVD", "shipment_id": w.shipment["id"]}
    before = (await get(client, ws, GENERATED))["items"]
    for url in (GEN, f"{GEN}/preview"):
        r = await client.post(url, json=body, headers=ws.headers())
        assert r.status_code == 422, r.text
        problem = r.json()
        assert problem["details"] == {
            "code": "doc_type_not_offered",
            "type": "EVD",
            "country": country,
        }
        assert "India" in problem["detail"]
    assert (await get(client, ws, GENERATED))["items"] == before  # nothing stored


async def test_evd_preview_in_india(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    before = (await get(client, ws, GENERATED))["items"]
    r = await client.post(
        f"{GEN}/preview",
        json={"type": "EVD", "shipment_id": w.shipment["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert "Terms of Payment" in html_lib.unescape(r.text)
    assert (await get(client, ws, GENERATED))["items"] == before


async def test_builtins_say_where_a_type_is_offered(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    builtins = await get(client, ws, f"{TEMPLATES}/builtin")
    by_type = {b["document_type_code"]: b for b in builtins}
    assert by_type["EVD"]["countries"] == ["IN"]
    assert by_type["EVD"]["name"] == "Export value declaration"
    for code in ("CI", "PL", "CUSTOMS_INV", "SLI"):
        assert by_type[code]["countries"] is None


async def test_blank_rows_are_filled_in_the_data_editor(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "EVD", shipment_id=w.shipment["id"])
    first = await client.get(f"{DOCS}/{gen['document_id']}/data", headers=ws.headers())
    assert first.status_code == 200, first.text
    rows = first.json()["data"]["master"]["pack_form"]["rows"]
    blank = next(i for i, r in enumerate(rows) if r["key"] is None)
    path = f"master.pack_form.rows.{blank}.value"
    r = await client.put(
        f"{DOCS}/{gen['document_id']}/data",
        json={"overrides": {path: "Synthetic sale at arm's length"}, "reason": "Filled in"},
        headers={**ws.headers(), "If-Match": first.headers["etag"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["master"]["pack_form"]["rows"][blank]["value"] == (
        "Synthetic sale at arm's length"
    )
    html = await html_of(client, ws, gen)
    assert "Synthetic sale at arm's length" in html


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "EVD", shipment_id=w.shipment["id"])
    for path in (f"{GENERATED}/{gen['id']}", f"{GENERATED}/{gen['id']}/html"):
        r = await client.get(path, headers=other_ws.headers())
        assert r.status_code == 404, r.text
    r = await client.get(f"{DOCS}/{gen['document_id']}/data", headers=other_ws.headers())
    assert r.status_code == 404, r.text
    r = await client.post(
        GEN, json={"type": "EVD", "shipment_id": w.shipment["id"]}, headers=other_ws.headers()
    )
    assert r.status_code == 404, r.text  # the shipment is not visible to tenant B
    assert (await get(client, other_ws, GENERATED))["items"] == []


async def test_generate_needs_documents_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    body = {"type": "EVD", "shipment_id": w.shipment["id"]}
    assert (await client.post(GEN, json=body, headers=viewer)).status_code == 403
    gen = await generate(client, ws, "EVD", shipment_id=w.shipment["id"])
    assert (await client.get(f"{GENERATED}/{gen['id']}", headers=viewer)).status_code == 200
