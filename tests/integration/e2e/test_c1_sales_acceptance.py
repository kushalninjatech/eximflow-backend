"""C1 exit check (SCOPE_OF_WORK §8, plan docs/plans/C1-sales.md), by hand with AI switched off, over
HTTP against the real database and RustFS:

enquiry → cost sheet → quotation + its document → revise once (v2) → margin below the floor
blocked until approved → accept → sales order → amend once with a reason → issue proforma (PI
number + PI document) → supplier PO from the SO → PO document → acknowledged + cargo-ready;
fulfilment shows the balance. No model is called on the way.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_pdf
from app.clients.pdf.base import PdfRenderer
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.orders_support import PO, QT, REQ, SO, if_match, master, transition

API = "/api/v1"


@pytest.fixture
def pdf() -> PdfRenderer:
    """A real PDF when Pango is installed (the gate sets its path), else the HTML stand-in."""
    return WeasyPrintRenderer() if weasyprint_available() else HtmlOnlyRenderer()


@pytest.fixture
def app(app: FastAPI, pdf: PdfRenderer) -> FastAPI:
    app.dependency_overrides[get_pdf] = lambda: pdf
    return app


async def call(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    code: int = 200,
    **params: Any,
) -> dict[str, Any]:
    r = await client.request(method, url, json=body, headers=headers, params=params or None)
    assert r.status_code == code, f"{method} {url}: {r.text}"
    data: dict[str, Any] = r.json()
    return data


async def test_c1_enquiry_to_supplier_po_by_hand_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace, pdf: PdfRenderer
) -> None:
    owner = ws.headers()
    await call(client, "PUT", f"{API}/ai/features/all", owner, {"enabled": False})
    features = await call(client, "GET", f"{API}/ai/features", owner)
    assert all(not f["enabled"] for f in features["features"])
    seller = await ws.add_member(Role.SALES, name="Sales Synthetic")
    approver = await ws.add_member(Role.FINANCE, name="Finance Synthetic")
    m = await master(client, ws)
    limits = await client.get(f"{API}/settings/approval-limits", headers=owner)
    await call(
        client,
        "PUT",
        f"{API}/settings/approval-limits",
        {**owner, "If-Match": limits.headers["ETag"]},
        {
            "margin_floor_pct": "10",
            "role_limits": [{"role": "finance", "amount": "50000", "currency": "USD"}],
        },
    )
    today = clock.now().date().isoformat()
    await call(
        client,
        "POST",
        f"{API}/fx-rates",
        owner,
        {"base": "USD", "quote": "INR", "rate": "83.25", "rate_date": today},
        code=201,
    )

    # 1. The enquiry (ENQ-02).
    enquiry = await call(
        client,
        "POST",
        REQ,
        seller,
        {
            "customer_id": m.customer,
            "source_channel": "email",
            "currency": "USD",
            "incoterm": "CIF",
            "incoterm_place": "Hamburg",
            "destination_country": "DE",
            "lines": [
                {
                    "description": "Acetone 99.5% min, 160 kg drums",
                    "product_id": m.acetone,
                    "quantity": "16000",
                    "unit": "KGM",
                    "target_price": "1.20",
                }
            ],
        },
        code=201,
    )

    # 2. The cost sheet (QUO-03): the ladder first, stateless, costs in rupees.
    elements = [
        {"code": "inland_origin", "basis": "per_lot", "amount": "25000", "currency": "INR"},
        {"code": "export_clearance", "basis": "per_lot", "amount": "8000", "currency": "INR"},
        {"code": "origin_terminal", "basis": "per_lot", "amount": "12000", "currency": "INR"},
        {"code": "main_freight", "basis": "per_lot", "amount": "1450"},
        {"code": "insurance", "basis": "percent", "rate_pct": "0.15"},
    ]
    ladder = await call(
        client,
        "POST",
        f"{API}/costing/calculate",
        seller,
        {
            "currency": "USD",
            "incoterm": "CIF",
            "margin_pct": "15",
            "lines": [
                {"quantity": "16000", "unit": "KGM", "unit_cost": "80", "cost_currency": "INR"}
            ],
            "elements": elements,
            "incentives": [{"code": "RODTEP", "rate_pct": "0.9"}],
        },
    )
    cif = next(t for t in ladder["ladder"] if t["incoterm"] == "CIF")
    assert cif["selected"] is True
    assert ladder["fx"][0]["source"] == "fx_table"

    # 3. The quotation from the enquiry, costed and priced by its sheet, and its document.
    q = await call(client, "POST", f"{REQ}/{enquiry['id']}/draft-quotation", seller, code=201)
    q_line = q["lines"][0]
    q = await call(
        client,
        "PATCH",
        f"{QT}/{q['id']}",
        {**seller, "If-Match": f'W/"{q["version"]}"'},
        {
            "lines": [
                {
                    "product_id": m.acetone,
                    "description": q_line["description"],
                    "quantity": q_line["quantity"],
                    "unit": q_line["unit"],
                    "supplier_id": m.supplier,
                }
            ]
        },
    )
    sheet = await call(
        client,
        "PUT",
        f"{QT}/{q['id']}/cost-sheet",
        {**seller, "If-Match": 'W/"0"'},
        {
            "margin_pct": "15",
            "apply_to_quotation": True,
            "lines": [
                {
                    "quotation_line_id": q["lines"][0]["id"],
                    "unit_cost": "80",
                    "cost_currency": "INR",
                }
            ],
            "elements": elements,
        },
    )
    assert sheet["applied_at"] is not None
    v1 = await call(client, "GET", f"{QT}/{q['id']}", seller)
    assert v1["pricing_status"] == "complete"
    assert v1["freight_amount"] == "1450.0000"
    assert Decimal(v1["margin_pct"]) >= Decimal(10)
    quote_doc = await call(
        client,
        "POST",
        f"{API}/documents/generate",
        seller,
        {"type": "QUOTATION", "quotation_id": v1["id"]},
        code=201,
    )
    assert quote_doc["doc_number"] == v1["ref"]
    assert quote_doc["mime_type"] == (
        "application/pdf" if isinstance(pdf, WeasyPrintRenderer) else "text/html"
    )
    v1 = await call(client, "POST", f"{QT}/{v1['id']}/transitions", seller, {"to": "sent"})

    # 4. The buyer pushes back: revise once (v2) at a lower price.
    v2 = await call(
        client,
        "POST",
        f"{QT}/{v1['id']}/revise",
        seller,
        {"reason": "Buyer asked for USD 1.10"},
        code=201,
    )
    assert v2["revision"] == 2
    cheaper = dict(v2["lines"][0])
    lines = [
        {
            "product_id": cheaper["product_id"],
            "description": cheaper["description"],
            "quantity": cheaper["quantity"],
            "unit": cheaper["unit"],
            "unit_price": "1.1000",
            "unit_cost": cheaper["unit_cost"],
            "supplier_id": cheaper["supplier_id"],
        }
    ]
    v2 = await call(
        client,
        "PATCH",
        f"{QT}/{v2['id']}",
        {**seller, "If-Match": f'W/"{v2["version"]}"'},
        {"lines": lines},
    )
    assert Decimal(v2["margin_pct"]) < Decimal(10)

    # 5. Below the floor: blocked until an approver within their limit approves.
    blocked = await client.post(f"{QT}/{v2['id']}/transitions", json={"to": "sent"}, headers=seller)
    assert blocked.status_code == 409
    assert blocked.json()["details"]["code"] == "below_margin_floor"
    await call(
        client,
        "POST",
        f"{QT}/{v2['id']}/margin-approval",
        seller,
        {"decision": "requested", "note": "Strategic buyer"},
    )
    approved = await call(
        client, "POST", f"{QT}/{v2['id']}/margin-approval", approver, {"decision": "approved"}
    )
    assert approved["margin_approval"]["status"] == "approved"
    v2 = await call(client, "POST", f"{QT}/{v2['id']}/transitions", seller, {"to": "sent"})
    versions = await call(client, "GET", f"{QT}/{v2['id']}/versions", seller)
    assert [(v["revision"], v["status"]) for v in versions["versions"]] == [
        (1, "superseded"),
        (2, "sent"),
    ]

    # 6. Accepted: the sales order.
    accepted = await call(
        client,
        "POST",
        f"{QT}/{v2['id']}/accept",
        seller,
        {
            "issue_pi": False,
            "customer_po_number": "RC-4471",
            "payment_method": "advance",
            "advance_pct": "30",
        },
        code=201,
    )
    so = accepted["sales_order"]
    assert (so["status"], so["pi_number"]) == ("draft", None)

    # 7. Amended once, with a reason.
    so_line = so["lines"][0]
    so = await call(
        client,
        "POST",
        f"{SO}/{so['id']}/amend",
        if_match(ws, so["version"]),
        {
            "reason": "Buyer added one tonne",
            "changes": {
                "latest_ship_date": "2027-01-31",
                "lines": [
                    {
                        "id": so_line["id"],
                        "product_id": so_line["product_id"],
                        "description": so_line["description"],
                        "quantity": "17000",
                        "unit": so_line["unit"],
                        "unit_price": so_line["unit_price"],
                        "unit_cost": so_line["unit_cost"],
                        "supplier_id": so_line["supplier_id"],
                    }
                ],
            },
        },
    )
    assert so["amendment_no"] == 1
    so_versions = await call(client, "GET", f"{SO}/{so['id']}/versions", owner)
    assert so_versions["versions"][1]["reason"] == "Buyer added one tonne"
    assert so_versions["versions"][1]["changes"]["lines.1.quantity"] == {
        "from": "16000.0000",
        "to": "17000.0000",
    }

    # 8. The proforma invoice: its number and its document.
    so = await call(client, "POST", f"{SO}/{so['id']}/issue-proforma", seller, {})
    assert so["status"] == "pi_issued"
    assert so["pi_number"]
    pi = so["proforma_document"]
    assert (pi["document_type_code"], pi["doc_number"]) == ("PI", so["pi_number"])
    pi_doc = await call(
        client, "GET", f"{API}/generated-documents/{pi['generated_document_id']}", owner
    )
    assert pi_doc["sales_order_id"] == so["id"]

    # 9. Confirmed by the buyer; the supplier PO from the order, and its document.
    so = await call(client, "POST", f"{SO}/{so['id']}/transitions", seller, {"to": "confirmed"})
    split = await call(client, "POST", f"{SO}/{so['id']}/purchase-orders", seller, code=201)
    po = split["purchase_orders"][0]
    assert po["supplier_id"] == m.supplier
    po_doc = await call(
        client,
        "POST",
        f"{API}/documents/generate",
        seller,
        {"type": "SUPPLIER_PO", "purchase_order_id": po["id"]},
        code=201,
    )
    assert po_doc["doc_number"] == po["ref"]

    # 10. Issued, then acknowledged by the supplier with a cargo-ready date.
    po = (await transition(client, ws, f"{PO}/{po['id']}", "issued")).json()
    po = await call(
        client,
        "PATCH",
        f"{PO}/{po['id']}",
        if_match(ws, po["version"]),
        {"acknowledged_on": today, "cargo_ready_date": "2027-01-15"},
    )
    assert (po["status"], po["acknowledged_on"], po["cargo_ready_date"]) == (
        "acknowledged",
        today,
        "2027-01-15",
    )
    assert po["document"]["generated_document_id"] == po_doc["id"]

    # 11. Fulfilment: everything still to ship; the supplier has it on order.
    fulfilment = await call(client, "GET", f"{SO}/{so['id']}/fulfilment", seller)
    line_ = fulfilment["lines"][0]
    assert (line_["ordered"], line_["shipped"], line_["balance"], line_["purchased"]) == (
        "17000.0000",
        "0.0000",
        "17000.0000",
        "17000.0000",
    )
    assert fulfilment["fully_shipped"] is False
    pipeline = await call(client, "GET", f"{API}/orders/pipeline", owner)
    orders = next(g for g in pipeline["groups"] if g["kind"] == "sales_order")
    confirmed = next(s for s in orders["stages"] if s["status"] == "confirmed")
    assert confirmed["count"] == 1
    assert confirmed["value_base"] is not None

    # AI off all the way: no model was asked anything.
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        runs = (await s.execute(text("SELECT count(*) FROM ai_runs"))).scalar_one()
    assert runs == 0
