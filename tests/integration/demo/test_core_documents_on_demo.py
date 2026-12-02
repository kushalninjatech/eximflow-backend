"""The core document set drafts from the demo data (Build Map row 97, ADR 0124), and the
consistency view reads it (ADR 0125). Read-only: previews store, number and propose nothing, so the
shared demo workspace stays as the other demo tests expect it."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.compose_constants import CORE_SHIPMENT_TYPES
from app.seed.demo import DemoClient, DemoReport, DemoWorld
from app.seed.demo_data import DEMO_ORG
from app.services.compose.agreement import extract_fields

API = "/api/v1"


@pytest.fixture
def api(demo: list[DemoReport], demo_world: DemoWorld) -> DemoClient:
    return demo_world.client(DEMO_ORG)


async def preview(api: DemoClient, body: dict[str, Any]) -> str:
    r = await api.http.post(f"{API}/documents/generate/preview", json=body, headers=api.headers())
    assert r.status_code == 200, (body, r.text)
    return r.text


async def shipment(api: DemoClient, ref: str) -> dict[str, Any]:
    items = (await api.get("shipments", limit=200))["items"]
    [found] = [s for s in items if s["ref"] == ref]
    detail: dict[str, Any] = await api.get(f"shipments/{found['id']}")
    return detail


async def test_every_core_document_drafts_from_the_demo_shipment_under_a_credit(
    api: DemoClient,
) -> None:
    ship = await shipment(api, "EXP-0406")
    assert ship["lc_id"] is not None
    for doc_type in CORE_SHIPMENT_TYPES:
        html = await preview(api, {"type": doc_type.value, "shipment_id": ship["id"]})
        assert extract_fields(html)["doc.number"] == ["DRAFT"], doc_type
    certificate = await preview(api, {"type": "BC", "shipment_id": ship["id"]})
    assert "WE HEREBY CERTIFY THAT ONE SET OF NON-NEGOTIABLE DOCUMENTS" in certificate
    advice = await preview(api, {"type": "SHIPPING_ADVICE", "shipment_id": ship["id"]})
    assert "COPY OF SHIPMENT ADVICE SENT TO APPLICANT" in advice
    invoice = await preview(api, {"type": "CI", "shipment_id": ship["id"]})
    # Meridian is an Indian exporter: its invoices carry the GST export endorsement.
    assert "SUPPLY MEANT FOR EXPORT" in invoice


async def test_the_proforma_drafts_from_a_demo_sales_order(api: DemoClient) -> None:
    orders = (await api.get("orders/sales-orders", limit=100))["items"]
    with_pi = [o for o in orders if o.get("pi_number")]
    assert with_pi
    html = await preview(api, {"type": "PI", "sales_order_id": with_pi[0]["id"]})
    assert extract_fields(html)["doc.number"] == [with_pi[0]["pi_number"]]


async def test_the_consistency_view_shows_the_demo_bl_draft_mismatches(api: DemoClient) -> None:
    ship = await shipment(api, "EXP-0409")
    view = await api.get(f"shipments/{ship['id']}/consistency")
    sources = [c["source"] for c in view["columns"]]
    assert {"MASTER", "CI", "PL", "BL_DRAFT", "LC", "EXPORT_DECL"} <= set(sources)
    [hs] = [r for r in view["rows"] if r["field_key"] == "goods.hs_code"]
    bl = hs["cells"][sources.index("BL_DRAFT")]
    assert bl["status"] == "mismatch"
    [flag] = [f for f in bl["flags"] if f["rule_key"] == "hs.consistent"]
    assert flag["severity"] == "blocking"
    assert flag["decision"] == "open"  # recorded by the demo's document check
    assert view["summary"]["blocking"] >= 1
    under_credit = await api.get(f"shipments/{(await shipment(api, 'EXP-0406'))['id']}/consistency")
    lc = next(c for c in under_credit["columns"] if c["source"] == "LC")
    assert lc["present"]
    assert lc["record_ref"] == "SYN/BE/LC/406"
