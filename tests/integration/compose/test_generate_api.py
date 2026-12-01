"""Document drafting end to end (ADR 0052, 0053): generated PI/CI/PL agree byte for byte with the
master data the API returns; numbering, versions, previews, exports, permissions and errors."""

from __future__ import annotations

import io
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import docx
import httpx
from openpyxl import load_workbook

from app.core.constants import Role
from app.services.compose.agreement import extract_fields
from tests.integration.compose.support import GEN, GENERATED, generate, get, post, world
from tests.integration.conftest import Workspace

SO = "/api/v1/orders/sales-orders"


def money(value: str, digits: int = 2) -> str:
    q = Decimal(value).quantize(Decimal(1).scaleb(-digits))
    return f"{q:,.{digits}f}"


def address_lines(a: dict[str, Any]) -> list[str]:
    names = {"DE": "GERMANY", "IN": "INDIA"}
    out = [a["line1"], a.get("line2") or "", f"{a.get('postal_code') or ''} {a['city']}".strip()]
    out += [a.get("region") or "", names[a["country"]]]
    return [x for x in out if x]


async def party_block(client: httpx.AsyncClient, ws: Workspace, party_id: str) -> list[str]:
    p = await get(client, ws, f"/api/v1/parties/{party_id}")
    return [p["legal_name"], *address_lines(p["addresses"][0])]


async def printed(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> dict[str, str]:
    r = await client.get(f"{GENERATED}/{generated_id}/html", headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    fields = extract_fields(r.text)
    for key, values in fields.items():
        assert len(set(values)) == 1, key
    return {k: v[0] for k, v in fields.items()}


async def test_proforma_invoice_agrees_with_the_sales_order(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PI", sales_order_id=w.sales_order["id"])
    so = await get(client, ws, f"{SO}/{w.sales_order['id']}")
    buyer = await party_block(client, ws, w.customer)
    out = await printed(client, ws, gen["id"])
    line = so["lines"][0]
    assert gen["doc_number"] == so["pi_number"]
    assert out["doc.number"] == so["pi_number"]
    assert out["buyer.name"] == buyer[0]
    assert out["buyer.address"] == "\n".join(buyer[1:])
    assert out["consignee.text"] == "\n".join(buyer)
    assert out["incoterm"] == so["incoterm"] == "FOB"
    assert out["incoterm.place"] == so["incoterm_place"]
    assert out["invoice.currency"] == so["currency"] == "USD"
    assert out["invoice.amount"] == money(so["total_amount"]) == "20,000.00"
    assert out["lines.0.description"] == line["description"]
    assert out["lines.0.quantity"] == "16000"
    assert Decimal(out["lines.0.quantity"]) == Decimal(line["quantity"])
    assert out["lines.0.unit"] == line["unit"]
    assert Decimal(out["lines.0.unit_price"]) == Decimal(line["unit_price"])
    assert out["lines.0.amount"] == money(line["line_total"])
    assert gen["document_type_code"] == "PI"
    assert gen["sales_order_id"] == w.sales_order["id"]
    assert gen["shipment_id"] is None
    assert gen["status"] == "proposed"
    assert gen["mime_type"] == "text/html"


async def test_invoice_and_packing_list_agree_with_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    buyer = await party_block(client, ws, w.customer)
    notify = await party_block(client, ws, w.notify)
    line = w.lines[0]
    ci = await printed(client, ws, (await generate(client, ws, "CI", shipment_id=sid))["id"])
    assert ci["consignee.text"] == "\n".join(buyer)  # no consignee on the shipment: the buyer
    assert ci["notify.text"] == "\n".join(notify)
    assert ci["transport.pol"] == w.shipment["pol"] == "INNSA"
    assert ci["transport.pod"] == w.shipment["pod"] == "DEHAM"
    assert ci["lines.0.hs_code"] == line["hs_code"] == "291411"
    assert ci["lines.0.amount"] == money(line["value_amount"]) == "20,000.00"
    assert ci["invoice.amount"] == "20,000.00"
    assert ci["lines.0.unit_price"] == "1.25"
    assert ci["doc.number"].startswith("INV/")

    pl = await printed(client, ws, (await generate(client, ws, "PL", shipment_id=sid))["id"])
    assert pl["consignee.text"] == ci["consignee.text"]
    assert Decimal(pl["lines.0.net_weight"]) == Decimal(line["net_weight"])
    assert Decimal(pl["lines.0.gross_weight"]) == Decimal(line["gross_weight"])
    assert pl["lines.0.weight_unit"] == "KGM"
    assert pl["lines.0.packages"] == str(line["packages_count"])
    assert pl["lines.0.package_type"] == "DR"
    assert pl["totals.gross_weight_kg"] == "17250.5"
    assert pl["totals.packages"] == "100"
    container = w.containers[0]
    assert pl["containers.0.number"] == container["container_number"]
    assert pl["containers.0.seals"] == ", ".join(container["seal_numbers"])
    assert pl["containers.0.size_type"] == container["size_type"]
    assert pl["doc.number"].startswith("PL/")


async def test_the_shipment_consignee_text_is_printed_verbatim(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    out = await printed(
        client, ws, (await generate(client, ws, "CI", shipment_id=w.shipment["id"]))["id"]
    )
    assert out["consignee.text"] == w.shipment["consignee_text"]
    assert out["lc.number"] == w.lc["lc_number"]  # type: ignore[index]
    # Goods description as per LC 45A, verbatim (UCP 600 art. 18(c)).
    assert out["goods.description"] == w.lc["goods_description"]  # type: ignore[index]


async def test_every_drafted_type_on_a_shipment(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    sid = w.shipment["id"]
    numbers = {}
    for doc_type in ("CI", "PL", "SI", "VGM", "COO", "INS", "LC_COVER", "PI"):
        gen = await generate(client, ws, doc_type, shipment_id=sid)
        assert gen["document_type_code"] == doc_type
        assert gen["template_ref"].startswith(f"builtin:{doc_type}:")
        numbers[doc_type] = gen["doc_number"]
    assert numbers["SI"].startswith("SI/")
    assert numbers["VGM"].startswith("VGM/")
    assert numbers["LC_COVER"].startswith("LCP/")
    assert numbers["PI"] == w.sales_order["pi_number"]
    # Dangerous goods data needs DG goods.
    r = await client.post(GEN, json={"type": "DGD", "shipment_id": sid}, headers=ws.headers())
    assert r.status_code == 409
    docs = await get(client, ws, f"/api/v1/documents?shipment_id={sid}")
    assert {d["source"] for d in docs["items"]} == {"generated"}


async def test_regenerating_keeps_the_number_and_versions_the_document(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    first = await generate(client, ws, "CI", shipment_id=sid, doc_date="2026-12-01")
    again = await generate(client, ws, "CI", shipment_id=sid, doc_date="2026-12-01")
    assert again["id"] == first["id"]  # same bytes: nothing new
    second = await generate(client, ws, "CI", shipment_id=sid, doc_date="2026-12-02")
    assert second["id"] != first["id"]
    assert second["doc_number"] == first["doc_number"]
    assert second["lineage_id"] == first["lineage_id"]
    assert second["document_version"] == 2
    old = await get(client, ws, f"{GENERATED}/{first['id']}")
    assert old["status"] == "superseded"
    # The superseded version can't be finalized any more.
    r = await client.post(
        f"/api/v1/approvals/{first['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert r.status_code == 409
    listed = await get(client, ws, f"{GENERATED}?shipment_id={sid}&type=CI")
    assert [g["id"] for g in listed["items"]] == [second["id"], first["id"]]


async def test_preview_numbers_stores_and_proposes_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    r = await client.post(
        f"{GEN}/preview", json={"type": "CI", "shipment_id": sid}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert extract_fields(r.text)["doc.number"] == ["DRAFT"]
    assert (await get(client, ws, f"{GENERATED}?shipment_id={sid}"))["items"] == []
    gen = await generate(client, ws, "CI", shipment_id=sid)
    assert gen["doc_number"].endswith("/0001")
    r = await client.post(
        f"{GEN}/preview", json={"type": "CI", "shipment_id": sid}, headers=ws.headers()
    )
    assert extract_fields(r.text)["doc.number"] == [gen["doc_number"]]


async def test_office_exports(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    r = await client.get(f"{GENERATED}/{ci['id']}/export?format=docx", headers=ws.headers())
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    cells = [
        c.text
        for t in docx.Document(io.BytesIO(r.content)).tables
        for row in t.rows
        for c in row.cells
    ]
    assert ci["doc_number"] in cells
    assert "20,000.00" in cells
    r = await client.get(f"{GENERATED}/{ci['id']}/export?format=xlsx", headers=ws.headers())
    sheet = load_workbook(io.BytesIO(r.content))["CI"]
    values = [v for row in sheet.iter_rows(values_only=True) for v in row if v is not None]
    assert "20,000.00" in values
    si = await generate(client, ws, "SI", shipment_id=w.shipment["id"])
    r = await client.get(f"{GENERATED}/{si['id']}/export?format=docx", headers=ws.headers())
    assert r.status_code == 409


async def test_finalize_marks_the_document_issued(client: httpx.AsyncClient, ws: Workspace) -> None:
    from app.clients.messaging.fake import FakeMessagingSender
    from app.clients.ratelimit.fake import MemoryRateLimiter
    from app.services.outbox_dispatcher import OutboxDispatcher

    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    approval = await get(client, ws, f"/api/v1/approvals/{gen['approval_id']}")
    assert approval["action_type"] == "finalize_document"
    assert approval["automation"] == "document_drafting"
    assert approval["subject_id"] == gen["document_id"]
    assert approval["status"] == "pending"
    r = await client.post(
        f"/api/v1/approvals/{gen['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    report = await OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    issued = await get(client, ws, f"{GENERATED}/{gen['id']}")
    assert issued["status"] == "issued"
    assert issued["issued_at"] is not None
    assert issued["approval_status"] == "approved"
    doc = await get(client, ws, f"/api/v1/documents/{gen['document_id']}")
    assert doc["status"] == "issued"
    # Dispatching again changes nothing (idempotent).
    again = await OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)
    assert again.claimed == 0


async def test_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    ops = await ws.add_member(Role.OPS)
    body = {"type": "CI", "shipment_id": w.shipment["id"]}
    assert (await client.post(GEN, json=body, headers=viewer)).status_code == 403
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"], headers=ops)
    assert (await client.get(f"{GENERATED}/{gen['id']}", headers=viewer)).status_code == 200
    assert (await client.post(f"{GEN}/preview", json=body, headers=viewer)).status_code == 200
    assert (await client.get("/api/v1/document-templates", headers=ops)).status_code == 403
    assert (await client.get("/api/v1/document-templates", headers=ws.headers())).status_code == 200
    assert (await client.post(GEN, json=body)).status_code == 401


async def test_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    h = ws.headers()
    missing = str(uuid.uuid4())
    cases: list[tuple[dict[str, Any], int]] = [
        ({"type": "CI", "shipment_id": missing}, 404),
        ({"type": "PI", "sales_order_id": missing}, 404),
        ({"type": "CI", "sales_order_id": w.sales_order["id"]}, 409),
        ({"type": "CI"}, 422),
        ({"type": "CI", "shipment_id": w.shipment["id"], "sales_order_id": missing}, 422),
        ({"type": "XX", "shipment_id": w.shipment["id"]}, 422),
        ({"type": "LC_COVER", "shipment_id": w.shipment["id"]}, 409),  # no LC
        ({"type": "CI", "shipment_id": w.shipment["id"], "template_id": missing}, 404),
    ]
    for body, code in cases:
        r = await client.post(GEN, json=body, headers=h)
        assert r.status_code == code, (body, r.text)
    assert (await client.get(f"{GENERATED}/{missing}", headers=h)).status_code == 404
    empty = await post(
        client,
        ws,
        "/api/v1/shipments",
        {
            "customer_id": w.customer,
            "destination_country": "DE",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_method": "advance",
        },
    )
    r = await client.post(GEN, json={"type": "CI", "shipment_id": empty["id"]}, headers=h)
    assert r.status_code == 409
    assert "goods" in r.json()["detail"]


async def test_generated_documents_are_isolated_between_workspaces(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    r = await client.get(f"{GENERATED}/{gen['id']}", headers=other_ws.headers())
    assert r.status_code == 404
    r = await client.post(
        GEN, json={"type": "CI", "shipment_id": w.shipment["id"]}, headers=other_ws.headers()
    )
    assert r.status_code == 404
    assert (await get(client, other_ws, GENERATED))["items"] == []
    assert date.fromisoformat(gen["doc_date"])
