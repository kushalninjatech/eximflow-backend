"""The consistency view (DOC-09, ADR 0125) over the API: the shipment's documents and records side
by side, field by field, mismatches flagged with their severity and recorded discrepancy."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.permissions import Role
from tests.integration.compose.support import generate, post, world
from tests.integration.conftest import Workspace
from tests.integration.orders_support import SO, master
from tests.integration.sales.support import confirmed_order
from tests.integration.test_query_counts import counting
from tests.synthetic_documents import pdf

API = "/api/v1"


async def view(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    *,
    headers: dict[str, str] | None = None,
    status: int = 200,
) -> dict[str, Any]:
    r = await client.get(
        f"{API}/shipments/{shipment_id}/consistency", headers=headers or ws.headers()
    )
    assert r.status_code == status, r.text
    data: dict[str, Any] = r.json()
    return data


def column(data: dict[str, Any], source: str) -> dict[str, Any]:
    [col] = [c for c in data["columns"] if c["source"] == source]
    return col


def cell(data: dict[str, Any], field_key: str, source: str) -> dict[str, Any]:
    [row] = [r for r in data["rows"] if r["field_key"] == field_key]
    index = [c["source"] for c in data["columns"]].index(source)
    found: dict[str, Any] = row["cells"][index]
    assert found["source"] == source
    return found


def row(data: dict[str, Any], field_key: str) -> dict[str, Any]:
    [found] = [r for r in data["rows"] if r["field_key"] == field_key]
    return found


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    doc_type: str,
    *,
    purchase_order_id: str | None = None,
) -> dict[str, Any]:
    form = {"document_type_code": doc_type, "shipment_id": shipment_id}
    if purchase_order_id:
        form["purchase_order_id"] = purchase_order_id
    r = await client.post(
        f"{API}/documents",
        files={"file": (f"{doc_type}.pdf", pdf([[doc_type, uuid.uuid4().hex]]), "application/pdf")},
        data=form,
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def enter(
    client: httpx.AsyncClient, ws: Workspace, document_id: str, field_key: str, value: str
) -> None:
    r = await client.patch(
        f"{API}/documents/{document_id}/fields/{field_key}",
        json={"value": value, "reason": "Typed from the forwarder's draft"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text


async def test_the_matrix_lines_up_documents_records_and_the_credit(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    sid = w.shipment["id"]
    ci = await generate(client, ws, "CI", shipment_id=sid)
    await generate(client, ws, "PL", shipment_id=sid)
    data = await view(client, ws, sid)
    assert data["shipment_ref"] == w.shipment["ref"]
    assert data["rules_source"] == "starter"
    assert w.lc is not None
    assert data["letter_of_credit_id"] == w.lc["id"]
    assert [c["source"] for c in data["columns"]] == [
        "MASTER",
        "BOOKING",
        "CI",
        "PL",
        "BL",
        "LC",
        "EXPORT_DECL",
    ]
    ci_col = column(data, "CI")
    assert ci_col["present"]
    assert ci_col["generated"]
    assert ci_col["core"]
    assert ci_col["document_id"] == ci["document_id"]
    assert ci_col["document_number"] == ci["doc_number"]
    assert not column(data, "BL")["present"]
    assert not column(data, "EXPORT_DECL")["present"]
    assert column(data, "LC")["record_ref"] == w.lc["lc_number"]
    # Values as each source has them; nothing disagrees.
    amount = cell(data, "invoice.amount", "CI")
    assert (amount["value"], amount["status"]) == ("20000", "ok")
    assert cell(data, "invoice.amount", "MASTER")["value"] == "20000"
    lc_amount = cell(data, "invoice.amount", "LC")
    assert lc_amount["value"] == "25000"
    assert lc_amount["evidence_ref"] == "lc:32B/39A"
    assert cell(data, "consignee.text", "CI")["value"] == (
        "TO THE ORDER OF SYNTHETIC BANK AG\nHAMBURG"
    )
    assert cell(data, "container.numbers", "PL")["value"] == "MSKU1234565"
    # Rows are the fields some document or record shows; the shipment record alone is no row.
    assert "transport.vessel" not in {r["field_key"] for r in data["rows"]}
    assert cell(data, "goods.gross_weight_kg", "BL")["status"] == "empty"
    assert data["summary"]["blocking"] == 0
    assert data["summary"]["mismatched_fields"] == 0
    assert all(r["status"] == "ok" for r in data["rows"])
    assert len(data["matrix_sha256"]) == 64
    assert data["last_check_run_id"] is not None  # drafting the documents ran the check


async def test_a_mismatch_is_flagged_then_clean_after_correction(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    sid = w.shipment["id"]
    ci = await generate(client, ws, "CI", shipment_id=sid)
    url = f"{API}/documents/{ci['document_id']}/data"
    etag = (await client.get(url, headers=ws.headers())).headers["etag"]
    changed = await client.put(
        url,
        json={"overrides": {"master.consignee_lines": ["TO ORDER", "ROTTERDAM"]}, "reason": "x"},
        headers={**ws.headers(), "If-Match": etag},
    )
    assert changed.status_code == 200, changed.text
    data = await view(client, ws, sid)
    consignee = cell(data, "consignee.text", "CI")
    assert consignee["status"] == "mismatch"
    assert consignee["severity"] == "blocking"
    [flag] = consignee["flags"]
    assert flag["rule_key"] == "consignee.consistent"
    assert flag["role"] == "subject"
    assert flag["reference"] == "UCP 600 Art. 14(d)"
    # Re-checking the edited document recorded the discrepancy: decide it from the screen.
    assert flag["decision"] == "open"
    assert flag["discrepancy_id"] is not None
    master = cell(data, "consignee.text", "MASTER")
    assert [f["role"] for f in master["flags"]] == ["reference"]
    assert master["status"] == "ok"
    assert row(data, "consignee.text")["status"] == "mismatch"
    assert data["summary"]["blocking"] == 1
    assert data["summary"]["mismatched_fields"] == 1
    before = data["matrix_sha256"]

    etag = changed.headers["etag"]
    fixed = await client.put(
        url,
        json={"overrides": {}, "reason": "Back to the record"},
        headers={**ws.headers(), "If-Match": etag},
    )
    assert fixed.status_code == 200, fixed.text
    data = await view(client, ws, sid)
    assert cell(data, "consignee.text", "CI")["status"] == "ok"
    assert data["summary"]["blocking"] == 0
    assert data["matrix_sha256"] != before


async def test_received_documents_records_and_the_declaration_are_compared(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    sid = w.shipment["id"]
    await generate(client, ws, "CI", shipment_id=sid)
    await generate(client, ws, "PL", shipment_id=sid)
    # The forwarder's BL draft, its key fields typed by hand (AI off).
    bl = await upload(client, ws, sid, "BL_DRAFT")
    await enter(client, ws, bl["id"], "goods.gross_weight_kg", "17300")
    await enter(client, ws, bl["id"], "transport.pod", "NLRTM")
    # The transport document record: on board after the credit's latest shipment date.
    await post(
        client,
        ws,
        f"{API}/shipments/{sid}/transport-documents",
        {"number": "SYNBL0000777", "on_board_date": "2027-12-05", "draft_document_id": bl["id"]},
    )
    # The shipping bill, declared FOB as the shipment is sold.
    await post(
        client,
        ws,
        f"{API}/customs-declarations",
        {
            "shipment_id": sid,
            "type_code": "SHIPPING_BILL",
            "number": f"{uuid.uuid4().int % 10_000_000:07d}",
            "declaration_date": "2026-11-20",
            "customs_office": "INNSA1",
            "currency": "USD",
            "value": "19000.00",
            "exchange_rate": "84.10",
            "data": {"sb_type": "drawback", "igst_status": "lut", "lut_arn": "AD2704260012345"},
            "lines": [
                {
                    "description": "Acetone 99.5% min, 160 kg drums",
                    "tariff_code": "29141100",
                    "quantity": "16000",
                    "quantity_unit": "KGM",
                    "value": "19000.00",
                    "data": {"scheme_code": "19", "rodtep": True, "drawback_serial_no": "290101"},
                }
            ],
        },
    )
    data = await view(client, ws, sid)
    sources = [c["source"] for c in data["columns"]]
    assert sources == ["MASTER", "BOOKING", "CI", "PL", "BL_DRAFT", "LC", "EXPORT_DECL"]
    bl_col = column(data, "BL_DRAFT")
    assert bl_col["document_id"] == bl["id"]
    assert bl_col["record_ref"] == "SYNBL0000777"
    assert column(data, "EXPORT_DECL")["present"]

    gross = cell(data, "goods.gross_weight_kg", "BL_DRAFT")
    assert (gross["value"], gross["status"], gross["severity"]) == ("17300", "mismatch", "blocking")
    pod = cell(data, "transport.pod", "BL_DRAFT")
    assert pod["status"] == "mismatch"
    assert {f["rule_key"] for f in pod["flags"]} >= {"pod.consistent"}
    # The record fills what the file doesn't show; the credit's 44C is the term it misses.
    on_board = cell(data, "transport.shipped_on_board_date", "BL_DRAFT")
    assert on_board["value"] == "2027-12-05"
    assert on_board["evidence_ref"] == "transport_documents.transport.shipped_on_board_date"
    assert [f["rule_key"] for f in on_board["flags"]] == ["lc.latest_shipment"]
    lc_term = cell(data, "transport.shipped_on_board_date", "LC")
    assert lc_term["value"] == "2027-11-30"
    assert [f["role"] for f in lc_term["flags"]] == ["lc"]
    # The declared FOB value against the FOB invoice: a warning, as the starter rule says.
    declared = cell(data, "invoice.amount", "EXPORT_DECL")
    assert (declared["value"], declared["status"], declared["severity"]) == (
        "19000",
        "mismatch",
        "warning",
    )
    assert cell(data, "customs.value", "EXPORT_DECL")["value"] == "19000"
    assert cell(data, "goods.hs_code", "EXPORT_DECL")["status"] == "ok"
    assert data["summary"]["blocking"] >= 3
    assert data["summary"]["warnings"] >= 1
    # Nothing was recorded by looking: the findings wait for a check run.
    assert data["summary"]["unrecorded"] >= 1
    run = await client.post(f"{API}/shipments/{sid}/check-runs", headers=ws.headers())
    assert run.status_code == 200, run.text


async def test_who_may_see_the_view(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await generate(client, ws, "CI", shipment_id=sid)
    viewer = await ws.add_member(Role.VIEWER)
    as_viewer = await view(client, ws, sid, headers=viewer)
    assert column(as_viewer, "CI")["present"]
    await view(client, other_ws, sid, status=404)
    await view(client, ws, str(uuid.uuid4()), status=404)
    r = await client.get(f"{API}/shipments/{sid}/consistency")
    assert r.status_code == 401


async def test_cost_bearing_documents_stay_hidden_from_roles_without_costs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    so = await confirmed_order(client, ws, await master(client, ws))
    split = await post(client, ws, f"{SO}/{so['id']}/purchase-orders", {})
    po = split["purchase_orders"][0]
    supplier_invoice = await upload(client, ws, sid, "COA", purchase_order_id=po["id"])
    await enter(client, ws, supplier_invoice["id"], "goods.gross_weight_kg", "99999")
    owner = await view(client, ws, sid)
    assert column(owner, "COA")["document_id"] == supplier_invoice["id"]
    viewer = await ws.add_member(Role.VIEWER)
    hidden = await view(client, ws, sid, headers=viewer)
    assert "COA" not in [c["source"] for c in hidden["columns"]]
    assert all(c["source"] != "COA" for r in hidden["rows"] for c in r["cells"])


async def test_a_shipment_without_goods_still_shows_its_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    bare = await post(
        client,
        ws,
        f"{API}/shipments",
        {
            "customer_id": w.customer,
            "destination_country": "DE",
            "pol": "INNSA",
            "pod": "DEHAM",
            "incoterm": "FOB",
            "payment_method": "advance",
            "consignee_text": "TO ORDER\nHAMBURG",
        },
    )
    bl = await upload(client, ws, bare["id"], "BL_DRAFT")
    await enter(client, ws, bl["id"], "transport.pol", "INMUN")
    data = await view(client, ws, bare["id"])
    assert cell(data, "transport.pol", "MASTER")["value"] == "INNSA"
    pol = cell(data, "transport.pol", "BL_DRAFT")
    assert (pol["value"], pol["status"]) == ("INMUN", "mismatch")
    assert [f["rule_key"] for f in pol["flags"]] == ["pol.consistent"]


async def test_the_view_runs_the_same_queries_however_many_lines_and_documents(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    sid = w.shipment["id"]
    await generate(client, ws, "CI", shipment_id=sid)
    bl = await upload(client, ws, sid, "BL_DRAFT")
    await enter(client, ws, bl["id"], "transport.pol", "INNSA")
    await view(client, ws, sid)  # warm caches (catalogs, rules)
    with counting(api_engine) as few:
        await view(client, ws, sid)
    for n in range(4):
        await post(
            client,
            ws,
            f"{API}/shipments/{sid}/lines",
            {
                "product_id": w.product,
                "description": f"Acetone lot {n}",
                "hs_code": "2914.11",
                "quantity": "10",
                "quantity_unit": "KGM",
                "value_amount": "12.50",
                "value_currency": "USD",
            },
        )
    for doc_type in ("COA", "INSP", "PHYTO"):
        doc = await upload(client, ws, sid, doc_type)
        await enter(client, ws, doc["id"], "goods.gross_weight_kg", "17250.5")
    await generate(client, ws, "PL", shipment_id=sid)
    with counting(api_engine) as many:
        data = await view(client, ws, sid)
    assert {"COA", "INSP", "PHYTO", "PL"} <= {c["source"] for c in data["columns"]}
    assert len(many) == len(few), (len(few), len(many))
