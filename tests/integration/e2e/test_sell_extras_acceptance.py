"""Sell extras exit check (P1-W1, plan docs/plans/P1-sell-extras.md), by hand with AI switched
off, over HTTP against the real database and RustFS:

enquiry → sample requested, dispatched by courier, approved by the buyer → quotation drafted from
the sample → cost sheet with the RoDTEP rate taken from the country pack (source, date, verified)
→ quotation sent and accepted → sales order → the buyer's PO differs (quantity) → confirming is
refused until the difference is decided → decided, confirmed → LC terms sheet prepared (document
through compose) and sent → the LC arrives with one deviation (a shorter presentation period),
flagged in its scrutiny. No model is called on the way.
"""

from __future__ import annotations

from datetime import timedelta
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
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, REQ, SO, master, transition

API = "/api/v1"
CUMIN_EXPORT_CODE = "09093129"  # RoDTEP 1% (Appendix 4R w.e.f. 10.10.2024), verified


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
) -> Any:
    r = await client.request(method, url, json=body, headers=headers, params=params or None)
    assert r.status_code == code, f"{method} {url}: {r.text}"
    return r.json() if r.content else None


async def test_sample_to_lc_scrutiny_by_hand_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    await call(client, "PUT", f"{API}/ai/features/all", h, {"enabled": False})
    features = await call(client, "GET", f"{API}/ai/features", h)
    assert all(not f["enabled"] for f in features["features"])
    m = await master(client, ws)
    await call(
        client,
        "PUT",
        f"{API}/products/{m.cumin}/classifications/IN",
        h,
        {"export_code": CUMIN_EXPORT_CODE},
        code=201,
    )
    today = clock.now().date()
    ship_by = today + timedelta(days=45)

    # 1. The enquiry (ENQ-02).
    enquiry = await call(
        client,
        "POST",
        REQ,
        h,
        {
            "customer_id": m.customer,
            "source_channel": "email",
            "currency": "USD",
            "incoterm": "CIF",
            "incoterm_place": "Hamburg",
            "destination_country": "DE",
            "destination_port": "DEHAM",
            "lines": [
                {
                    "description": "Cumin seeds, machine cleaned",
                    "product_id": m.cumin,
                    "quantity": "10000",
                    "unit": "KGM",
                }
            ],
        },
        code=201,
    )

    # 2. A sample: requested, dispatched by courier, approved (SMP-03/04/05).
    sample = await call(
        client,
        "POST",
        f"{API}/samples",
        h,
        {
            "customer_id": m.customer,
            "requirement_id": enquiry["id"],
            "lines": [
                {
                    "product_id": m.cumin,
                    "description": "Cumin seeds sample",
                    "quantity": "1",
                    "unit": "KGM",
                }
            ],
            "cost_currency": "INR",
            "goods_cost": "350.00",
        },
        code=201,
    )
    sample = await call(
        client,
        "POST",
        f"{API}/samples/{sample['id']}/dispatch",
        {**h, "If-Match": f'W/"{sample["version"]}"'},
        {
            "courier_name": "Synthetic Express",
            "tracking_number": "SE998877IN",
            "courier_cost": "1800",
        },
    )
    assert (sample["status"], sample["tracking_number"]) == ("dispatched", "SE998877IN")
    assert sample["total_cost"] == "2150.0000"
    sample = await call(
        client,
        "POST",
        f"{API}/samples/{sample['id']}/feedback",
        h,
        {"outcome": "approved", "notes": "Aroma and purity as required"},
    )
    converted = await call(
        client,
        "POST",
        f"{API}/samples/{sample['id']}/convert-to-quotation",
        h,
        {
            "currency": "USD",
            "incoterm": "CIF",
            "incoterm_place": "Hamburg",
            "lines": [{"sample_line_id": sample["lines"][0]["id"], "quantity": "10000"}],
        },
        code=201,
    )
    assert converted["sample"]["status"] == "converted"
    quotation = await call(client, "GET", f"{QT}/{converted['quotation_id']}", h)
    assert quotation["requirement_id"] == enquiry["id"]

    # 3. Cost sheet with the refund rate from the country pack (QUO-03).
    preview = await call(client, "GET", f"{QT}/{quotation['id']}/incentive-rates", h)
    (rate,) = preview["rates"]
    assert (rate["programme"], rate["rate_pct"], rate["verified"]) == ("RODTEP", "1.0000", True)
    assert rate["valid_from"] == "2024-10-10"
    assert rate["sources"]
    sheet = await call(
        client,
        "PUT",
        f"{QT}/{quotation['id']}/cost-sheet",
        {**h, "If-Match": 'W/"0"'},
        {
            "margin_pct": "15",
            "lines": [{"quotation_line_id": quotation["lines"][0]["id"], "unit_cost": "2.10"}],
            "elements": [
                {"code": "main_freight", "basis": "per_lot", "amount": "1500"},
                {"code": "insurance", "basis": "percent", "rate_pct": "0.2"},
            ],
            "incentives": [{"code": "RODTEP", "source": "pack"}],
            "apply_to_quotation": True,
        },
    )
    fob = next(t for t in sheet["result"]["ladder"] if t["incoterm"] == "FOB")
    (rodtep,) = fob["incentives"]
    assert rodtep["lines"][0]["rate_pct"] == "1.0000"
    assert rodtep["amount"] != "0.0000"
    assert sheet["result"]["incentive_rates"][0]["status"] == "applied"
    quotation = await call(client, "GET", f"{QT}/{quotation['id']}", h)
    assert quotation["pricing_status"] == "complete"

    # 4. Sent, accepted: a sales order with its PI.
    await call(client, "POST", f"{QT}/{quotation['id']}/transitions", h, {"to": "sent"})
    accepted = await call(
        client,
        "POST",
        f"{QT}/{quotation['id']}/accept",
        h,
        {"payment_method": "lc_sight", "latest_ship_date": ship_by.isoformat()},
        code=201,
    )
    order = accepted["sales_order"]
    assert order["pi_number"]

    # 5. The buyer's PO differs from the quotation (SO-03, SO-02h).
    unit_price = quotation["lines"][0]["unit_price"]
    po = await call(
        client,
        "POST",
        f"{SO}/{order['id']}/buyer-pos",
        h,
        {
            "po_number": "RC-PO-2026-118",
            "po_date": today.isoformat(),
            "currency": "USD",
            "incoterm": "CIF",
            "incoterm_place": "Hamburg",
            "lines": [
                {
                    "description": "Cumin seeds",
                    "product_id": m.cumin,
                    "quantity": "9500",
                    "unit": "KGM",
                    "unit_price": unit_price,
                }
            ],
        },
        code=201,
    )
    [difference] = po["differences"]
    assert (difference["code"], difference["severity"]) == ("line_quantity", "warning")
    r = await transition(client, ws, f"{SO}/{order['id']}", "confirmed")
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "buyer_po_differences_open"
    po = await call(
        client,
        "POST",
        f"{SO}/{order['id']}/buyer-pos/{po['id']}/decisions",
        {**h, "If-Match": f'W/"{po["version"]}"'},
        {
            "items": [
                {
                    "difference_id": difference["id"],
                    "decision": "accepted",
                    "note": "Buyer takes 9.5 t; amend the order",
                }
            ]
        },
    )
    assert po["summary"]["can_confirm"] is True
    confirmed = await call(
        client, "POST", f"{SO}/{order['id']}/transitions", h, {"to": "confirmed"}
    )
    assert confirmed["status"] == "confirmed"
    history = await call(
        client, "GET", f"{API}/audit", h, subject_type="sales_order", subject_id=order["id"]
    )
    assert any(
        d["field"] == "buyer_po.differences.line_quantity.line_1"
        for e in history["items"]
        for d in e.get("diffs") or []
    )

    # 6. The LC terms sheet, generated and sent before the LC is opened (LC-07).
    terms_sheet = await call(client, "POST", f"{SO}/{order['id']}/lc-terms-sheets", h, {}, code=201)
    assert terms_sheet["document"]["document_type_code"] == "LC_TERMS"
    terms = terms_sheet["terms"]
    assert terms["presentation_days"] == 21
    assert terms["port_of_discharge"] == "DEHAM"
    terms_sheet = await call(
        client,
        "POST",
        f"{SO}/{order['id']}/lc-terms-sheets/{terms_sheet['id']}/mark-sent",
        {**h, "If-Match": f'W/"{terms_sheet["version"]}"'},
        {},
    )
    assert terms_sheet["status"] == "sent"

    # 7. The LC arrives with one deviation: 14 days to present instead of 21 (LC-03c).
    lc = await call(
        client,
        "POST",
        f"{API}/letters-of-credit",
        h,
        {
            "lc_number": "SYNLC260118",
            "currency": terms["currency"],
            "amount": terms["amount"],
            "tolerance_plus_pct": terms["tolerance_plus_pct"],
            "tolerance_minus_pct": terms["tolerance_minus_pct"],
            "expiry_date": terms["expiry_date"],
            "expiry_place": "INDIA",
            "latest_shipment_date": terms["latest_shipment_date"],
            "presentation_days": 14,
            "partial_shipments": "allowed",
            "transhipment": "allowed",
            "port_of_loading": "ANY PORT IN INDIA",
            "port_of_discharge": "DEHAM HAMBURG",
            "draft_terms": "AT SIGHT",
            "goods_description": terms["goods_description"],
            "documents_required_text": (
                "+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS\n"
                "+PACKING LIST IN 3 ORIGINALS\n"
                "+FULL SET OF CLEAN ON BOARD OCEAN BILLS OF LADING\n"
                "+INSURANCE CERTIFICATE FOR 110 PCT OF CIF VALUE"
            ),
            "sales_order_id": order["id"],
        },
        code=201,
    )
    scrutiny = await call(client, "GET", f"{API}/letters-of-credit/{lc['id']}/scrutiny", h)
    assert scrutiny["terms_sheet"]["id"] == terms_sheet["id"]
    assert scrutiny["summary"]["deviations"] == 1
    flagged = [i for i in scrutiny["items"] if i["deviations"]]
    assert [i["clause_key"] for i in flagged] == ["48"]
    assert "terms_sheet_deviation" in flagged[0]["flags"]
    assert scrutiny["other_deviations"] == []

    # No model was called on the way.
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        runs = (await s.execute(text("SELECT count(*) FROM ai_runs"))).scalar_one()
    assert runs == 0
