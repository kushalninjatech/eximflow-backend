"""The export declaration proposed from the filed shipping bill's document (CUS-04, #648, ADR
0720), over HTTP: create and update proposals that the declaration routes accept unchanged,
mismatches with the invoice (IGST refund flag), errors, AI off, isolation and roles.

The shipping bill's fields are typed through `PATCH /documents/{id}/fields/{key}` (the manual twin
of Document reading); the invoice side is a synthetic shipment with one line (1,000 KGM) and a
received commercial invoice."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.audit import AuditLog, DomainEvent
from app.models.customs import CustomsDeclaration
from app.models.extraction import ExtractionRun
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import API, code, match, ok, sb_date
from tests.integration.shipments.conftest import add_line, make_party, make_shipment
from tests.integration.tax_returns.test_tax_returns_api import register
from tests.integration.tax_returns.test_tax_returns_api import upload as upload_return
from tests.packs.gstr1_samples import OTHER_GSTIN, dump, gstr1
from tests.packs.gstr1_samples import invoice as gst_invoice
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio

PROPOSALS = f"{API}/customs-declarations/proposals"
DECLARATIONS = f"{API}/customs-declarations"
INVOICE_NO = "SYN-2026-0417"
GSTIN = "27AAPFU0939F1ZV"
BAD_GSTIN = "27AAPFU0939F1ZX"  # wrong check character


def header(**overrides: str) -> dict[str, str]:
    """A synthetic shipping bill on payment of IGST, as printed."""
    out = {
        "customs.declaration_number": "48 21937",
        "customs.declaration_date": sb_date().isoformat(),
        "customs.office": "INNSA1",
        "invoice.number": INVOICE_NO,
        "invoice.currency": "USD",
        "customs.value": "12,400.00",
        "customs.exchange_rate": "83.45",
        "customs.value_local": "10,34,780.00",
        "shipper.customs_id": "AAPFU0939F",
        "shipper.tax_id": GSTIN,
        "shipper.bank_code": "05100051234560",
        "customs.export_tax_basis": "On payment of IGST",
        "customs.export_tax_amount": "18,450.00",
    }
    out.update(overrides)
    return out


ITEM = {
    "line.description": "Black pepper whole",
    "line.hs_code": "0904.11.10",
    "line.quantity": "950 KGS",
    "line.amount": "12,400.00",
    "line.scheme_code": "60",
    "line.duty_remission_amount": "1,000.00",
    "line.drawback_amount": "880.00",
    "line.drawback_serial_no": "0904A",
}


async def type_field(
    client: httpx.AsyncClient,
    doc: str,
    key: str,
    value: str,
    headers: dict[str, str],
    *,
    row: int | None = None,
) -> None:
    r = await client.patch(
        f"{API}/documents/{doc}/fields/{key}",
        json={"value": value, "reason": "Typed from the shipping bill"},
        params={"row_index": row} if row is not None else None,
        headers=headers,
    )
    assert r.status_code == 200, r.text


async def upload(
    client: httpx.AsyncClient, headers: dict[str, str], type_code: str, **subject: str
) -> str:
    r = await client.post(
        f"{API}/documents",
        files={
            "file": (f"{type_code}.pdf", pdf([[type_code, uuid.uuid4().hex]]), "application/pdf")
        },
        data={"document_type_code": type_code, **subject},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    body = r.json()
    return str((body.get("document") or body)["id"])


async def sb_document(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    sid: str,
    fields: dict[str, str] | None = None,
    items: list[dict[str, str]] | None = None,
) -> str:
    doc = await upload(client, headers, "EXPORT_DECL", shipment_id=sid)
    for key, value in (header() if fields is None else fields).items():
        await type_field(client, doc, key, value, headers)
    for row, item in enumerate([ITEM] if items is None else items):
        for key, value in item.items():
            await type_field(client, doc, key, value, headers, row=row)
    return doc


async def invoiced_shipment(
    client: httpx.AsyncClient, ws: Workspace, headers: dict[str, str] | None = None
) -> str:
    """An Indian FOB export: one line of 1,000 KGM black pepper and a received invoice."""
    h = headers or ws.headers()
    customer = await make_party(client, ws)
    r = await client.post(
        f"{API}/shipments",
        json={
            "customer_id": customer,
            "origin_country": "IN",
            "destination_country": "DE",
            "pol": "INNSA",
            "pod": "DEHAM",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_method": "advance",
        },
        headers=h,
    )
    sid = str((await ok(r, 201))["id"])
    line = await client.post(
        f"{API}/shipments/{sid}/lines",
        json={
            "description": "Black pepper whole",
            "hs_code": "0904.11",
            "quantity": "1000",
            "quantity_unit": "KGM",
            "packages_count": 40,
            "package_type": "BG",
            "net_weight": "1000",
            "gross_weight": "1040",
            "weight_unit": "KGM",
            "value_amount": "12400.00",
            "value_currency": "USD",
        },
        headers=h,
    )
    await ok(line, 201)
    ci = await upload(client, h, "CI", shipment_id=sid)
    await type_field(client, ci, "invoice.number", INVOICE_NO, h)
    return sid


async def propose(client: httpx.AsyncClient, doc: str, headers: dict[str, str]) -> httpx.Response:
    return await client.post(PROPOSALS, json={"document_id": doc}, headers=headers)


async def count[T](ws: Workspace, model: type[T], *conditions: object) -> int:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        stmt = select(func.count()).select_from(model).where(*conditions)  # type: ignore[arg-type]
        return int((await s.execute(stmt)).scalar_one())


def expected_create(sid: str) -> dict[str, Any]:
    return {
        "shipment_id": sid,
        "type_code": "SHIPPING_BILL",
        "number": "4821937",
        "declaration_date": sb_date().isoformat(),
        "customs_office": "INNSA1",
        "value_basis": "FOB",
        "currency": "USD",
        "value": "12400.00",
        "exchange_rate": "83.45",
        "base_value": "1034780.00",
        "data": {
            "iec": "AAPFU0939F",
            "gstin": GSTIN,
            "ad_code": "05100051234560",
            "igst_status": "igst_paid",
            "igst_amount": "18450.00",
            "sb_type": "drawback",
        },
        "lines": [
            {
                "line_no": 1,
                "description": "Black pepper whole",
                "tariff_code": "09041110",
                "quantity": "950",
                "quantity_unit": "KGM",
                "value": "12400.00",
                "data": {
                    "scheme_code": "60",
                    "rodtep_amount": "1000.00",
                    "rodtep": True,
                    "drawback_amount": "880.00",
                    "drawback": True,
                    "drawback_serial_no": "0904A",
                },
            }
        ],
    }


def mismatches(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["field_key"]: m for m in data["mismatches"]}


# ---------------------------------------------------------------- AC2 create


async def test_create_proposal_round_trips(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await invoiced_shipment(client, ws)
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    assert (data["action"], data["country"], data["type_code"]) == (
        "create",
        "IN",
        "SHIPPING_BILL",
    )
    assert (data["document_id"], data["shipment_id"]) == (doc, sid)
    assert data["existing_declaration_id"] is None
    assert data["existing_version"] is None
    assert data["update"] is None
    assert data["create"] == expected_create(sid)
    assert data["issues"] == []
    number = next(s for s in data["sources"] if s["path"] == "number")
    assert number["field_key"] == "customs.declaration_number"
    assert number["value_text"] == "48 21937"
    assert number["status"] == "corrected"  # typed by a person
    assert number["row_index"] is None
    qty = next(s for s in data["sources"] if s["path"] == "lines.1.quantity")
    assert (qty["field_key"], qty["row_index"]) == ("line.quantity", 0)
    assert "data.lut_arn" not in data["create"]["data"]
    created = await client.post(DECLARATIONS, json=data["create"], headers=ws.headers())
    sb = await ok(created, 201)
    assert (sb["number"], sb["status"], sb["data"]["igst_status"]) == (
        "4821937",
        "filed",
        "igst_paid",
    )
    assert sb["lines"][0]["quantity_unit"] == "KGM"


async def test_proposal_writes_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await invoiced_shipment(client, ws)
    doc = await sb_document(client, ws.headers(), sid)
    before = (
        await count(ws, AuditLog),
        await count(ws, DomainEvent),
        await count(ws, CustomsDeclaration),
        await count(ws, AIRun),
        await count(ws, ExtractionRun),
    )
    await ok(await propose(client, doc, ws.headers()))
    await ok(await propose(client, doc, ws.headers()))
    after = (
        await count(ws, AuditLog),
        await count(ws, DomainEvent),
        await count(ws, CustomsDeclaration),
        await count(ws, AIRun),
        await count(ws, ExtractionRun),
    )
    assert after == before


# ---------------------------------------------------------------- AC3 update


async def test_update_proposal_only_differences(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await invoiced_shipment(client, ws)
    draft = await ok(
        await client.post(
            DECLARATIONS,
            json={
                "shipment_id": sid,
                "type_code": "SHIPPING_BILL",
                "customs_office": "INNSA1",
                "currency": "USD",
                "data": {
                    "sb_type": "drawback",
                    "igst_status": "igst_paid",
                    "igst_amount": "18450.00",
                },
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert draft["status"] == "draft"
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    assert data["action"] == "update"
    assert data["create"] is None
    assert (data["existing_declaration_id"], data["existing_version"]) == (
        draft["id"],
        draft["version"],
    )
    update = data["update"]
    # Office, currency, value basis, IGST status and amount and SB type agree: not sent.
    assert set(update) == {
        "number",
        "declaration_date",
        "value",
        "exchange_rate",
        "base_value",
        "data",
        "lines",
    }
    assert update["data"] == {"iec": "AAPFU0939F", "gstin": GSTIN, "ad_code": "05100051234560"}
    assert update["lines"][0]["quantity"] == "950"
    r = await client.patch(
        f"{DECLARATIONS}/{draft['id']}",
        json=update,
        headers={**ws.headers(), **match(data["existing_version"])},
    )
    patched = await ok(r)
    assert (patched["number"], patched["status"]) == ("4821937", "filed")
    assert patched["data"]["igst_status"] == "igst_paid"
    assert patched["data"]["gstin"] == GSTIN
    # Recorded as the document says: nothing left to change.
    again = await ok(await propose(client, doc, ws.headers()))
    assert (again["action"], again["existing_version"]) == ("update", patched["version"])
    assert again["update"] == {}


# ---------------------------------------------------------------- AC4 mismatches


async def test_mismatches_with_invoice(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await invoiced_shipment(client, ws)
    doc = await sb_document(
        client, ws.headers(), sid, header(**{"invoice.number": "SYN-2026-0471"})
    )
    data = await ok(await propose(client, doc, ws.headers()))
    found = mismatches(data)
    qty = found["line.quantity"]
    assert (qty["result"], qty["rule"], qty["row_ref"], qty["label"]) == (
        "blocking",
        "line_quantity",
        "line:1",
        "Item 1: Quantity",
    )
    assert (qty["declaration_value"], qty["invoice_value"], qty["invoice_source"]) == (
        "950 KGS",
        "1000 KGM",
        "MASTER",
    )
    assert qty["blocks_igst_refund"] is False
    number = found["invoice.number"]
    assert (number["result"], number["label"], number["row_ref"]) == (
        "blocking",
        "Invoice number",
        None,
    )
    assert (number["declaration_value"], number["invoice_value"], number["invoice_source"]) == (
        "SYN-2026-0471",
        INVOICE_NO,
        "CI",
    )
    assert number["blocks_igst_refund"] is True
    assert all(m["result"] in ("blocking", "check") for m in data["mismatches"])
    assert "line.hs_code" not in found  # 0904.11.10 vs 0904.11: same item


async def test_igst_flag_only_when_igst_paid(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await invoiced_shipment(client, ws)
    fields = header(**{"invoice.number": "SYN-2026-0471", "customs.export_tax_basis": "LUT"})
    doc = await sb_document(client, ws.headers(), sid, fields)
    data = await ok(await propose(client, doc, ws.headers()))
    assert data["create"]["data"]["igst_status"] == "lut"
    assert "igst_amount" not in data["create"]["data"]
    number = mismatches(data)["invoice.number"]
    assert (number["result"], number["blocks_igst_refund"]) == ("blocking", False)
    # Under LUT the pack wants the LUT's ARN, which the document didn't give.
    assert any(i["path"] == "data.lut_arn" and i["severity"] == "error" for i in data["issues"])


# ---------------------------------------------------------------- #955 GSTR-1 side


async def gstr1_line(
    client: httpx.AsyncClient,
    ws: Workspace,
    *extra: dict[str, Any],
    gstin: str = GSTIN,
    fp: str = "112026",
    exp_typ: str = "WPAY",
    registered: bool = True,
    **kw: Any,
) -> None:
    """Upload a GSTR-1 whose Table 6A line is this shipping bill's (number 4821937)."""
    if registered:
        await register(ws, gstin)
    values: dict[str, Any] = {
        "sbnum": "4821937",
        "sbdt": sb_date().strftime("%d-%m-%Y"),
        "sbpcode": "INNSA1",
        "txval": "1034780.00",
        "iamt": "18450.00",
    }
    values.update(kw)
    body = gstr1(gst_invoice(**values), *extra, gstin=gstin, fp=fp, exp_typ=exp_typ)
    r = await upload_return(client, ws.headers(), dump(body))
    assert r.status_code == 201, r.text


async def test_sb005_compares_with_gst_invoice_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    await gstr1_line(client, ws, inum="EXP/26-27/041")
    doc = await sb_document(client, ws.headers(), sid)  # SB prints the commercial invoice number
    data = await ok(await propose(client, doc, ws.headers()))
    number = mismatches(data)["invoice.number"]
    assert (number["declaration_value"], number["invoice_value"], number["invoice_source"]) == (
        INVOICE_NO,
        "EXP/26-27/041",
        "GSTR1",
    )
    assert number["blocks_igst_refund"] is True
    assert data["notes"] == []
    # The SB carrying the GST invoice number agrees, whatever the commercial invoice says.
    doc = await sb_document(
        client, ws.headers(), sid, header(**{"invoice.number": "EXP/26-27/041"})
    )
    data = await ok(await propose(client, doc, ws.headers()))
    assert "invoice.number" not in mismatches(data)
    assert not [m for m in data["mismatches"] if m["rule"] == "gstr1_amount"]


async def test_no_gstr1_line_falls_back_with_a_note(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    doc = await sb_document(
        client, ws.headers(), sid, header(**{"invoice.number": "SYN-2026-0471"})
    )
    data = await ok(await propose(client, doc, ws.headers()))
    number = mismatches(data)["invoice.number"]
    assert (number["invoice_value"], number["invoice_source"]) == (INVOICE_NO, "CI")
    assert len(data["notes"]) == 1
    assert "no GSTR-1 line" in data["notes"][0].replace("No GSTR-1", "no GSTR-1")


async def test_igst_amount_and_taxable_value_differences_are_checks(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    await gstr1_line(client, ws, inum=INVOICE_NO, iamt="17000.00", txval="1000000.00")
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    found = mismatches(data)
    assert "invoice.number" not in found
    igst = found["customs.export_tax_amount"]
    assert (igst["result"], igst["declaration_value"], igst["invoice_value"]) == (
        "check",
        "18450.00",
        "17000.00",
    )
    assert (igst["invoice_source"], igst["blocks_igst_refund"]) == ("GSTR1", False)
    taxable = found["customs.taxable_value"]
    assert (taxable["result"], taxable["invoice_value"]) == ("check", "1000000.00")


async def test_lut_shipping_bill_has_no_gstr1_comparison(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    await gstr1_line(client, ws, inum="EXP/26-27/041")
    fields = header(**{"invoice.number": "SYN-2026-0471", "customs.export_tax_basis": "LUT"})
    doc = await sb_document(client, ws.headers(), sid, fields)
    data = await ok(await propose(client, doc, ws.headers()))
    assert data["notes"] == []
    assert "GSTR1" not in {m["invoice_source"] for m in data["mismatches"]}


async def test_same_shipping_bill_in_two_uploads_counts_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    await gstr1_line(client, ws, inum=INVOICE_NO, fp="102026", iamt="10000.00")
    await gstr1_line(client, ws, inum=INVOICE_NO, fp="112026", registered=False)
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    assert not [m for m in data["mismatches"] if m["rule"] == "gstr1_amount"]


async def test_same_number_at_another_port_is_not_this_shipping_bill(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    await gstr1_line(client, ws, sbpcode="INMUN1", inum="EXP/OTHER-PORT")
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    assert len(data["notes"]) == 1
    assert mismatches(data).get("invoice.number") is None
    # With both ports' lines in one return, the SB's own port's line is the one compared.
    other = gst_invoice(sbnum="4821937", sbpcode="INMUN1", inum="EXP/OTHER-PORT")
    await gstr1_line(client, ws, other, fp="122026", registered=False, inum="EXP/26-27/041")
    data = await ok(await propose(client, doc, ws.headers()))
    number = mismatches(data)["invoice.number"]
    assert number["invoice_value"] == "EXP/26-27/041"
    assert data["notes"] == []


async def test_lines_of_another_gstin_are_not_used(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    await register(ws, GSTIN)  # the SB's declared GSTIN, with no upload
    await gstr1_line(client, ws, gstin=OTHER_GSTIN, inum="EXP/26-27/041")
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    assert len(data["notes"]) == 1
    assert all(m["invoice_source"] != "GSTR1" for m in data["mismatches"])


async def test_gstr1_line_filed_without_payment_blocks(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await invoiced_shipment(client, ws)
    await gstr1_line(client, ws, exp_typ="WOPAY", inum=INVOICE_NO)
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    found = mismatches(data)["customs.export_tax_basis"]
    assert (found["result"], found["rule"], found["blocks_igst_refund"]) == (
        "blocking",
        "gstr1_without_payment",
        True,
    )
    assert data["notes"] == []
    assert not [m for m in data["mismatches"] if m["rule"] == "gstr1_amount"]


# ---------------------------------------------------------------- AC5 errors


async def test_wrong_type_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    ci = await upload(client, ws.headers(), "CI", shipment_id=sid)
    r = await propose(client, ci, ws.headers())
    assert r.status_code == 422, r.text
    assert code(r) == "document_not_export_declaration"


async def test_no_shipment_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    from tests.integration.payments.support import customer, sales_order

    so = await sales_order(client, ws, await customer(client, ws))
    doc = await upload(client, ws.headers(), "EXPORT_DECL", sales_order_id=so["id"])
    r = await propose(client, doc, ws.headers())
    assert r.status_code == 422, r.text
    assert code(r) == "document_without_shipment"
    unknown = await propose(client, str(uuid.uuid4()), ws.headers())
    assert unknown.status_code == 404
    extra = await client.post(
        PROPOSALS, json={"document_id": doc, "shipment_id": str(uuid.uuid4())}, headers=ws.headers()
    )
    assert extra.status_code == 422  # strict body: the document alone decides


async def test_reading_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    doc = await upload(client, ws.headers(), "EXPORT_DECL", shipment_id=sid)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    for status in ("queued", "running"):
        async with tenant_session(ctx, ws.sessions) as s:
            run = ExtractionRun(
                tenant_id=ws.tenant_id,
                document_id=uuid.UUID(doc),
                trigger="manual",
                status=status,
                state={},
                ai_run_ids=[],
            )
            s.add(run)
        r = await propose(client, doc, ws.headers())
        assert r.status_code == 409, r.text
        assert code(r) == "document_reading"
        assert r.json()["details"]["status"] == status
        async with tenant_session(ctx, ws.sessions) as s:
            await s.delete(await s.get(ExtractionRun, run.id))


async def test_pack_issues_returned(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await invoiced_shipment(client, ws)
    doc = await sb_document(client, ws.headers(), sid, header(**{"shipper.tax_id": BAD_GSTIN}))
    data = await ok(await propose(client, doc, ws.headers()))
    assert data["action"] == "create"
    assert data["create"]["data"]["gstin"] == BAD_GSTIN
    (issue,) = [i for i in data["issues"] if i["path"] == "data.gstin"]
    assert (issue["code"], issue["severity"]) == ("field_invalid", "error")
    assert "check character" in issue["message"]
    refused = await client.post(DECLARATIONS, json=data["create"], headers=ws.headers())
    assert refused.status_code == 422
    assert code(refused) == "declaration_invalid"


# ---------------------------------------------------------------- AC6 manual twin


async def test_typed_fields_ai_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    off = await client.put(
        f"{API}/ai/features/document_reading", json={"enabled": False}, headers=ws.headers()
    )
    assert off.status_code == 200, off.text
    runs = await count(ws, AIRun)
    sid = await invoiced_shipment(client, ws)
    doc = await sb_document(client, ws.headers(), sid)
    data = await ok(await propose(client, doc, ws.headers()))
    assert data["create"] == expected_create(sid)
    assert all(s["status"] == "corrected" for s in data["sources"])  # typed
    assert await count(ws, AIRun) == runs


# ---------------------------------------------------------------- AC8 isolation and roles


async def test_other_tenant_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    await add_line(client, ws, sid)
    doc = await sb_document(client, ws.headers(), sid)
    assert (await propose(client, doc, ws.headers())).status_code == 200
    r = await propose(client, doc, other_ws.headers())
    assert r.status_code == 404, r.text


async def test_other_entity_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    entities = (await ok(await client.get(f"{API}/entities", headers=ws.headers())))["items"]
    default = next(e for e in entities if e["is_default"])["id"]
    other = (
        await ok(
            await client.post(
                f"{API}/entities",
                json={
                    "code": "GUJ",
                    "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                    "country": "IN",
                    "base_currency": "INR",
                    "timezone": "Asia/Kolkata",
                },
                headers=ws.headers(),
            ),
            201,
        )
    )["id"]
    in_other = {**ws.headers(), "X-Entity-Id": other}
    sid = await invoiced_shipment(client, ws, in_other)
    doc = await sb_document(client, in_other, sid)
    member = await ws.add_member(Role.ADMIN)
    me = await ok(await client.get(f"{API}/me", headers=member))
    members = await client.get(f"{API}/workspace/members", headers=ws.headers())
    assert members.status_code == 200, members.text
    row = next(m for m in members.json() if m["user_id"] == me["user_id"])
    await ok(
        await client.put(
            f"{API}/workspace/members/{row['membership_id']}/entities",
            json={"entity_ids": [default]},
            headers=ws.headers(),
        )
    )
    assert (await propose(client, doc, member)).status_code == 404
    assert (await propose(client, doc, in_other)).status_code == 200


async def test_viewer_403(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    doc = await upload(client, ws.headers(), "EXPORT_DECL", shipment_id=sid)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await propose(client, doc, viewer)).status_code == 403
