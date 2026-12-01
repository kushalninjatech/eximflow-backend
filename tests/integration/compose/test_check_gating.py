"""Every generated document runs through the document check before Approvals; a blocking
discrepancy blocks its approval (BUILD_PROMPT §8.5, ADR 0053)."""

from __future__ import annotations

import httpx
from sqlalchemy import text

from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.compose.support import GENERATED, generate, get, world
from tests.integration.conftest import Workspace


async def _dispatch(ws: Workspace) -> None:
    await OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)


async def test_a_blocking_discrepancy_blocks_approval_until_resolved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # The LC is for USD 100.00 (+/-5%); the invoice is USD 20,000.00.
    w = await world(client, ws, lc_amount="100,00")
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["status"] == "blocked"
    assert gen["blocking_count"] >= 1
    assert gen["check_run_id"] is not None
    blocking = [f for f in gen["findings"] if f["severity"] == "blocking"]
    assert blocking
    assert all(f["subject_source"].split("#")[0] == "CI" for f in blocking)

    approval = await get(client, ws, f"/api/v1/approvals/{gen['approval_id']}")
    assert "blocking_discrepancy" in approval["risk_flags"]
    assert "blocking" in approval["reasoning"]["reasoning"]
    doc = await get(client, ws, f"/api/v1/documents/{gen['document_id']}")
    assert doc["status"] == "discrepancy"
    shipment = await get(client, ws, f"/api/v1/shipments/{w.shipment['id']}")
    assert shipment["risk_level"] == "blocking"

    r = await client.post(
        f"/api/v1/approvals/{gen['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert "blocking discrepancy" in r.json()["detail"]
    assert r.json()["details"]["blocking_rules"]
    assert (await get(client, ws, f"/api/v1/approvals/{gen['approval_id']}"))["status"] == "pending"

    # A person accepts the discrepancy (e.g. an amendment is on its way): approval goes through.
    open_rows = await get(
        client,
        ws,
        f"/api/v1/discrepancies?shipment_id={w.shipment['id']}&status=open&severity=blocking",
    )
    for row in open_rows["items"]:
        r = await client.post(
            f"/api/v1/discrepancies/{row['id']}/accept",
            json={"note": "Amendment requested"},
            headers=ws.headers(),
        )
        assert r.status_code == 200, r.text
    r = await client.post(
        f"/api/v1/approvals/{gen['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    await _dispatch(ws)
    assert (await get(client, ws, f"{GENERATED}/{gen['id']}"))["status"] == "issued"


async def test_a_clean_document_has_no_blocking_findings(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["status"] == "proposed"
    assert gen["blocking_count"] == 0
    approval = await get(client, ws, f"/api/v1/approvals/{gen['approval_id']}")
    assert "blocking_discrepancy" not in approval["risk_flags"]


async def test_the_dispatcher_refuses_if_a_blocker_appears_after_approval(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    r = await client.post(
        f"/api/v1/approvals/{ci['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert r.status_code == 200
    # Before the outbox runs, someone regenerates the invoice: the approved version is stale.
    await generate(client, ws, "CI", shipment_id=w.shipment["id"], doc_date="2026-12-31")
    await _dispatch(ws)
    stale = await get(client, ws, f"{GENERATED}/{ci['id']}")
    assert stale["status"] == "superseded"
    async with tenant_session(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM), ws.sessions
    ) as s:
        rows = await s.execute(
            text("SELECT status, last_error FROM outbox WHERE approval_id = :a"),
            {"a": ci["approval_id"]},
        )
        assert [tuple(r) for r in rows] == [("failed", "refused")]


async def test_sales_order_documents_are_checked_by_the_pure_engine(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PI", sales_order_id=w.sales_order["id"])
    assert gen["check_run_id"] is None  # no shipment: no stored discrepancies
    assert gen["blocking_count"] == 0
    assert gen["status"] == "proposed"
