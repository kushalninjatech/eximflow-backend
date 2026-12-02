"""B3B documents-gaps acceptance (ADRs 0124, 0125), with AI switched off, over HTTP only:

a shipment under a letter of credit → every document of the core set generated from its data
(real PDFs where Pango is installed) → all finalised → the consistency view is clean → a
deliberate mismatch (the forwarder's BL draft with another gross weight and consignee) shows on
the view, a document check records it → corrected by hand → the view is clean again and the check
marks the discrepancies fixed."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from app.api.deps import get_pdf, get_upload_scanner
from app.clients.pdf.base import PdfRenderer
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from app.clients.scanning.fake import FakeScanner
from app.core.compose_constants import CORE_SHIPMENT_TYPES
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from tests.integration.compose.support import world
from tests.integration.conftest import Workspace
from tests.synthetic_documents import pdf as synthetic_pdf

API = "/api/v1"
LC = (
    ":20:SYN/LC/{tag}\n:31C:261101\n:31D:271231HAMBURG\n:32B:USD25000,00\n:39A:5/5\n"
    ":44C:271130\n:45A:ACETONE 99.5 PCT MIN IN 160 KG DRUMS AS PER PROFORMA INVOICE\n"
    ":46A:+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS\n+PACKING LIST IN 3 COPIES\n"
    "+FULL SET CLEAN ON BOARD BILLS OF LADING MADE OUT TO ORDER\n"
    "+BENEFICIARY'S CERTIFICATE CERTIFYING THAT ONE SET OF NON-NEGOTIABLE DOCUMENTS HAS BEEN"
    " SENT TO THE APPLICANT BY COURIER WITHIN 5 DAYS AFTER SHIPMENT.\n"
    "+COPY OF SHIPMENT ADVICE SENT TO APPLICANT WITHIN 3 DAYS AFTER SHIPMENT\n"
)
CONSIGNEE = "TO THE ORDER OF SYNTHETIC BANK AG\nHAMBURG"


@pytest.fixture
def pdf() -> PdfRenderer:
    """A real PDF when Pango is installed (the gate sets its path), else the HTML stand-in."""
    return WeasyPrintRenderer() if weasyprint_available() else HtmlOnlyRenderer()


@pytest.fixture
def app(app: FastAPI, pdf: PdfRenderer) -> FastAPI:
    app.dependency_overrides[get_pdf] = lambda: pdf
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


async def call(
    client: httpx.AsyncClient,
    ws: Workspace,
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    *,
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> Any:
    r = await client.request(
        method, f"{API}{url}", json=body, headers={**ws.headers(), **(headers or {})}
    )
    assert r.status_code == status, f"{method} {url}: {r.status_code} {r.text}"
    return r.json() if r.content else None


def cell(view: dict[str, Any], field_key: str, source: str) -> dict[str, Any]:
    sources = [c["source"] for c in view["columns"]]
    [row] = [r for r in view["rows"] if r["field_key"] == field_key]
    found: dict[str, Any] = row["cells"][sources.index(source)]
    return found


async def enter(
    client: httpx.AsyncClient,
    ws: Workspace,
    document_id: str,
    field_key: str,
    value: str,
    etag: str | None = None,
) -> str:
    r = await client.patch(
        f"{API}/documents/{document_id}/fields/{field_key}",
        json={"value": value, "reason": "Typed from the forwarder's draft"},
        headers={**ws.headers(), **({"If-Match": etag} if etag else {})},
    )
    assert r.status_code == 200, r.text
    return r.headers["etag"]


async def test_core_document_set_and_consistency_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace, pdf: PdfRenderer
) -> None:
    await call(client, ws, "PUT", "/ai/features/all", {"enabled": False})
    w = await world(client, ws, lc_text=LC)
    sid = w.shipment["id"]
    await call(
        client,
        ws,
        "POST",
        f"/shipments/{sid}/transport-documents",
        {"number": "SYNBL0000042", "issue_date": "2026-12-12", "on_board_date": "2026-12-11"},
        status=201,
    )

    # 1. Every document of the core set, from the shipment's (and its order's) data.
    generated: dict[str, dict[str, Any]] = {}
    generated["PI"] = await call(
        client,
        ws,
        "POST",
        "/documents/generate",
        {"type": "PI", "sales_order_id": w.sales_order["id"]},
        status=201,
    )
    # The covering letter last, so it lists everything it encloses.
    order = [t.value for t in CORE_SHIPMENT_TYPES if t.value != "LC_COVER"] + ["LC_COVER"]
    for doc_type in order:
        generated[doc_type] = await call(
            client,
            ws,
            "POST",
            "/documents/generate",
            {"type": doc_type, "shipment_id": sid},
            status=201,
        )
    for doc_type, gen in generated.items():
        assert gen["status"] == "proposed", (doc_type, gen["findings"])
        expected = "application/pdf" if isinstance(pdf, WeasyPrintRenderer) else "text/html"
        assert gen["mime_type"] == expected, doc_type
    cover = await call(client, ws, "GET", f"/documents/{generated['LC_COVER']['document_id']}/data")
    enclosed = {e["type_code"] for e in cover["data"]["master"]["enclosures"]}
    assert {"CI", "PL", "BC", "SHIPPING_ADVICE", "COO", "DRAFT"} <= enclosed

    # 2. All finalised: issued and locked.
    for doc_type, gen in generated.items():
        final = await call(client, ws, "POST", f"/documents/{gen['document_id']}/finalize")
        assert final["document"]["status"] == "issued", doc_type
        assert final["document"]["locked_at"] is not None, doc_type

    # 3. The consistency view: the core columns, nothing disagrees.
    view = await call(client, ws, "GET", f"/shipments/{sid}/consistency")
    sources = [c["source"] for c in view["columns"]]
    assert sources[:2] == ["MASTER", "BOOKING"]
    assert {"CI", "PL", "BL_DRAFT", "LC", "EXPORT_DECL", "BC", "SHIPPING_ADVICE"} <= set(sources)
    assert view["summary"]["blocking"] == 0, [
        (r["field_key"], c["source"], c["flags"])
        for r in view["rows"]
        for c in r["cells"]
        if c["status"] != "ok" and c["flags"]
    ]
    assert view["summary"]["mismatched_fields"] == 0
    assert cell(view, "invoice.amount", "CI")["value"] == "20000"
    assert cell(view, "transport.bl_number", "SHIPPING_ADVICE")["value"] == "SYNBL0000042"

    # 4. A deliberate mismatch: the forwarder's BL draft shows another weight and consignee.
    upload = await client.post(
        f"{API}/documents",
        files={
            "file": ("bl-draft.pdf", synthetic_pdf([["BL", uuid.uuid4().hex]]), "application/pdf")
        },
        data={"document_type_code": "BL_DRAFT", "shipment_id": sid},
        headers=ws.headers(),
    )
    assert upload.status_code == 201, upload.text
    bl = upload.json()
    notify = cell(view, "notify.text", "MASTER")["raw"]
    await enter(client, ws, bl["id"], "notify.text", notify)  # as the record has it
    weight_etag = await enter(client, ws, bl["id"], "goods.gross_weight_kg", "17300")
    consignee_etag = await enter(client, ws, bl["id"], "consignee.text", "TO ORDER\nROTTERDAM")
    view = await call(client, ws, "GET", f"/shipments/{sid}/consistency")
    weight = cell(view, "goods.gross_weight_kg", "BL_DRAFT")
    assert (weight["value"], weight["status"], weight["severity"]) == (
        "17300",
        "mismatch",
        "blocking",
    )
    assert weight["document_id"] == bl["id"]
    assert cell(view, "consignee.text", "BL_DRAFT")["status"] == "mismatch"
    assert cell(view, "goods.gross_weight_kg", "PL")["status"] == "ok"
    assert view["summary"]["blocking"] == 2
    assert view["summary"]["unrecorded"] == 2

    # A document check (by hand) records them; the screen links each flag to its discrepancy.
    run = await call(client, ws, "POST", f"/shipments/{sid}/check-runs")
    assert run["blocking_count"] >= 2
    view = await call(client, ws, "GET", f"/shipments/{sid}/consistency")
    flags = cell(view, "goods.gross_weight_kg", "BL_DRAFT")["flags"]
    [recorded] = [f for f in flags if f["rule_key"] == "weight.gross.consistent"]
    assert recorded["decision"] == "open"
    assert recorded["discrepancy_id"] is not None
    assert view["summary"]["unrecorded"] == 0
    detail = await call(client, ws, "GET", f"/shipments/{sid}")
    assert detail["open_blocking_discrepancies"] >= 2

    # 5. Corrected by hand: the view is clean and the next check marks them fixed.
    await enter(client, ws, bl["id"], "goods.gross_weight_kg", "17250.5", weight_etag)
    await enter(client, ws, bl["id"], "consignee.text", CONSIGNEE, consignee_etag)
    view = await call(client, ws, "GET", f"/shipments/{sid}/consistency")
    assert view["summary"]["blocking"] == 0
    assert view["summary"]["mismatched_fields"] == 0
    assert cell(view, "goods.gross_weight_kg", "BL_DRAFT")["status"] == "ok"
    rerun = await call(client, ws, "POST", f"/shipments/{sid}/check-runs")
    assert recorded["discrepancy_id"] in rerun["fixed_discrepancy_ids"]
    detail = await call(client, ws, "GET", f"/shipments/{sid}")
    assert detail["open_blocking_discrepancies"] == 0

    # With AI off, nothing here called a model.
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(AIRun))).scalar_one() == 0
