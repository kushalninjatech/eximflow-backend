"""P1 product quality, accepted end to end over HTTP with AI switched off (ADRs 0133-0135),
synthetic data only:

a product spec put in force -> a supplier approved (preferred, last price) -> goods bought on a
purchase order and inspected against the PO line and the shipment line -> the certificate of
analysis generated through the document engine and finalised -> the GCC destination asks for a
Halal certificate and the buyer for a CoA: both show on the shipment checklist, satisfied by the
product's Halal certificate and the finalised CoA -> the certificate's expiry reminder fires as a
task. No model is called; another workspace sees none of it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.db.session import tenant_session
from app.models.task import Task
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.conftest import Workspace
from tests.integration.quality.support import (
    API,
    INSPECTIONS,
    PRODUCTS,
    match,
    ok,
    param_id,
    party,
    product,
    purchase_order,
    sys_ctx,
)

pytestmark = pytest.mark.asyncio

SHIP = f"{API}/shipments"
NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


def requirement(checklist: dict[str, Any], code: str) -> dict[str, Any]:
    return next(d for d in checklist["documents"] if d["document_type_code"] == code)


async def test_product_quality_by_hand_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, owner_engine: AsyncEngine
) -> None:
    h = ws.headers()
    off = ok(await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=h))
    assert all(not f["enabled"] for f in off["features"])

    # 1. The product and its specification, put in force.
    gelatin = await product(
        client,
        ws,
        name="Gelatin 250 bloom (synthetic)",
        category="food",
        hs_code="35030010",
        grade="Food grade",
        cas_number=None,
        attributes={"flags": ["animal_origin", "food"]},
    )
    pid = gelatin["id"]
    draft = ok(
        await client.post(
            f"{PRODUCTS}/{pid}/specs",
            json={
                "title": "Export, edible",
                "effective_from": "2026-01-01",
                "parameters": [
                    {
                        "name": "Gel strength",
                        "method": "GME bloom",
                        "unit": "g",
                        "min_value": "240",
                        "max_value": "260",
                    },
                    {"name": "Moisture", "unit": "%", "max_value": "15", "round_to": 1},
                    {"name": "Arsenic", "unit": "ppm", "max_value": "1", "min_inclusive": True},
                    {"name": "Salmonella", "kind": "text", "accepted_values": ["Absent in 25 g"]},
                ],
            },
            headers=h,
        ),
        201,
    )
    spec = ok(
        await client.patch(
            f"{PRODUCTS}/{pid}/specs/{draft['id']}",
            json={"status": "active"},
            headers={**h, **match(draft["version"])},
        )
    )
    assert (spec["status"], spec["grade"]) == ("active", "Food grade")

    # 2. The supplier, approved and preferred.
    supplier = await party(client, ws, ["supplier"], legal_name="Synthetic Gelatin Works")
    row = ok(
        await client.post(
            f"{PRODUCTS}/{pid}/suppliers",
            json={
                "supplier_id": supplier["id"],
                "supplier_product_code": "SGW-250",
                "lead_time_days": 28,
                "moq": "5",
                "moq_unit": "TNE",
                "approval_status": "approved",
                "preferred": True,
            },
            headers=h,
        ),
        201,
    )
    assert (row["approval_status"], row["preferred"], row["approved_on"] is not None) == (
        "approved",
        True,
        True,
    )

    # 3. Goods bought, and the shipment they leave on (to the UAE).
    po = await purchase_order(client, ws, str(supplier["id"]), pid, price="5.2500")
    po_line = po["lines"][0]["id"]
    suppliers = ok(await client.get(f"{PRODUCTS}/{pid}/suppliers", headers=h))["items"]
    assert (suppliers[0]["last_price"], suppliers[0]["last_price_source"]) == (
        "5.2500",
        "purchase_order",
    )
    buyer = await party(client, ws, ["customer"], country="AE", legal_name="Synthetic Foods LLC")
    rule = await client.post(
        f"{API}/parties/{buyer['id']}/document-requirements",
        json={"document_type_code": "COA", "needed_by_stage": "docs", "copies": 2},
        headers=h,
    )
    assert rule.status_code == 201, rule.text
    shipment = ok(
        await client.post(
            SHIP,
            json={
                "customer_id": buyer["id"],
                "destination_country": "AE",
                "incoterm": "CFR",
                "incoterm_place": "Jebel Ali",
                "payment_method": "open_account",
            },
            headers=h,
        ),
        201,
    )
    sid = shipment["id"]
    line = ok(
        await client.post(
            f"{SHIP}/{sid}/lines",
            json={
                "product_id": pid,
                "description": "Gelatin 250 bloom, food grade",
                "quantity": "16000",
                "quantity_unit": "KGM",
            },
            headers=h,
        ),
        201,
    )
    checklist = ok(await client.get(f"{SHIP}/{sid}/requirements", headers=h))
    assert requirement(checklist, "HALAL")["status"] == "missing"
    assert requirement(checklist, "HALAL")["reasons"][0]["pack_code"] == "GCC"
    assert requirement(checklist, "COA")["status"] == "missing"

    # 4. The quality check against the PO line and the shipment line.
    p = spec
    insp = ok(
        await client.post(
            INSPECTIONS,
            json={
                "product_id": pid,
                "inspection_type": "incoming",
                "inspected_on": "2026-11-28",
                "batch_number": "SGW-2611-07",
                "manufactured_on": "2026-11-15",
                "expires_on": "2031-11-14",
                "quantity": "16",
                "quantity_unit": "TNE",
                "purchase_order_line_id": po_line,
                "shipment_line_id": line["id"],
                "results": [
                    {"spec_parameter_id": param_id(p, "Gel strength"), "result": "252"},
                    {"spec_parameter_id": param_id(p, "Moisture"), "result": "15.04"},
                    {"spec_parameter_id": param_id(p, "Arsenic"), "result": "< 0.1"},
                    {"spec_parameter_id": param_id(p, "Salmonella"), "result": "Absent in 25 g"},
                ],
            },
            headers=h,
        ),
        201,
    )
    assert (insp["purchase_order_id"], insp["shipment_id"]) == (po["id"], sid)
    # 15.04 rounds to 15.0: within the maximum under the rounding rule.
    assert insp["outcome"] == "pass", insp["results"]
    done = ok(
        await client.patch(
            f"{INSPECTIONS}/{insp['id']}",
            json={"status": "completed", "disposition": "accepted"},
            headers={**h, **match(insp["version"])},
        )
    )
    assert (done["status"], done["outcome"]) == ("completed", "pass")

    # 5. The certificate of analysis, generated and finalised.
    gen = ok(
        await client.post(
            f"{API}/documents/generate",
            json={"type": "COA", "inspection_id": insp["id"]},
            headers=h,
        ),
        201,
    )
    assert gen["doc_number"].startswith("COA/")
    html = (await client.get(f"{API}/generated-documents/{gen['id']}/html", headers=h)).text
    assert "SGW-2611-07" in html
    assert "Absent in 25 g" in html
    fin = ok(await client.post(f"{API}/documents/{gen['document_id']}/finalize", headers=h))
    assert fin["document"]["locked_at"] is not None
    assert ok(await client.get(f"{INSPECTIONS}/{insp['id']}", headers=h))["coa"]["locked"] is True

    # 6. The product's Halal certificate covers the destination's requirement; the CoA the buyer's.
    with clock.frozen_at(NOW):
        cert = ok(
            await client.post(
                f"{PRODUCTS}/{pid}/certificates",
                json={
                    "certificate_type": "halal",
                    "number": "SHC-2026-118",
                    "issuer_name": "Synthetic Halal Authority",
                    "valid_from": "2026-02-01",
                    "valid_to": "2026-12-20",
                    "markets": ["GCC"],
                },
                headers=h,
            ),
            201,
        )
        checklist = ok(await client.get(f"{SHIP}/{sid}/requirements", headers=h))
    assert cert["status"] == "expiring"
    assert requirement(checklist, "HALAL")["status"] == "approved"
    coa = requirement(checklist, "COA")
    assert (coa["status"], coa["current_document_id"]) == ("approved", gen["document_id"])

    # 7. The expiry reminder fires as a task on the certificate.
    at = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
    with clock.frozen_at(at):
        report = await TimerDispatchService(ws.sessions).fire_due(sys_ctx(ws), now=at)
    assert report.fired >= 1
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        tasks = list(
            (
                await s.execute(select(Task).where(Task.record_id == uuid.UUID(str(cert["id"]))))
            ).scalars()
        )
    assert [t.source for t in tasks] == ["timer"]
    assert "Renew Halal" in tasks[0].title

    # Nothing called a model, and another workspace sees none of it.
    async with owner_engine.connect() as conn:
        runs = (
            await conn.execute(
                text("SELECT count(*) FROM ai_runs WHERE tenant_id = :t"), {"t": ws.tenant_id}
            )
        ).scalar_one()
    assert runs == 0
    for url in (
        f"{INSPECTIONS}/{insp['id']}",
        f"{PRODUCTS}/{pid}/specs",
        f"{PRODUCTS}/{pid}/certificates",
    ):
        assert (await client.get(url, headers=other_ws.headers())).status_code == 404
