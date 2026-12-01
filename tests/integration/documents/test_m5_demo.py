"""The M5 demo path end to end, across every module (BUILD_PROMPT §16 M5, ADR 0040-0042):

parties/products -> quotation -> accept -> sales order -> shipment from the order -> booking with
cut-offs -> BL draft + CI uploaded -> fields written as the extraction workflow writes them ->
document check -> HS code mismatch -> correction request proposed through ApprovalService ->
approved -> outbox -> Composio channel adapter (fake Composio) -> sent, provider id recorded ->
corrected BL draft -> check passes -> documents approved or waived -> the shipment moves through
its guards to sea.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select

from app.clients.channels.composio import ComposioMessagingSender
from app.clients.composio.base import Tools
from app.clients.composio.fake import FakeComposioClient
from app.clients.messaging.composio import ComposioOutboundSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.delivery import OutboundSend
from app.models.integration import IntegrationConnection
from app.models.outbox import OutboxItem
from app.services.delivery_service import SendingConnections, SentKeyService
from app.services.integration_service import connection_resolver
from app.services.outbox_dispatcher import DispatchSettings, OutboxDispatcher
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import extract, item, render, uploaded
from tests.integration.orders_support import QT, SO, line, sent_quotation
from tests.synthetic_documents import pdf

SHIP = "/api/v1/shipments"


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def post(
    client: httpx.AsyncClient, ws: Workspace, url: str, body: dict[str, Any] | None, code: int
) -> dict[str, Any]:
    r = await client.post(url, json=body, headers=ws.headers())
    assert r.status_code == code, f"{url}: {r.text}"
    data: dict[str, Any] = r.json()
    return data


async def step(
    client: httpx.AsyncClient, ws: Workspace, sid: str, track: str, to: str
) -> httpx.Response:
    return await client.post(
        f"{SHIP}/{sid}/transitions", json={"track": track, "to": to}, headers=ws.headers()
    )


async def test_m5_demo_path(client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage) -> None:
    tag = uuid.uuid4().hex[:6]
    now = clock.now().replace(microsecond=0)

    # ---------------------------------------------------------------- master data
    customer = await post(
        client,
        ws,
        "/api/v1/parties",
        {
            "legal_name": f"Rhein Chemie Synthetic {tag} GmbH",
            "roles": ["customer"],
            "country": "DE",
        },
        201,
    )
    forwarder = await post(
        client,
        ws,
        "/api/v1/parties",
        {
            "legal_name": f"BlueWave Logistics Synthetic {tag}",
            "roles": ["freight_forwarder"],
            "country": "IN",
            "email_domains": ["bluewave.example"],
        },
        201,
    )
    contact = await post(
        client,
        ws,
        f"/api/v1/parties/{forwarder['id']}/contacts",
        {"name": "Ravi Synthetic", "email": f"ops-{tag}@bluewave.example"},
        201,
    )
    carrier = await post(
        client,
        ws,
        "/api/v1/parties",
        {"legal_name": f"Synthetic Line {tag} A/S", "roles": ["shipping_line"], "country": "DK"},
        201,
    )
    yarn = await post(
        client,
        ws,
        "/api/v1/products",
        {
            "sku": f"YARN-{tag}",
            "name": "Combed cotton yarn Ne 30 (synthetic)",
            "category": "textiles",
            "hs_code": "520523",
            "unit": "KGM",
        },
        201,
    )

    # ---------------------------------------------------------------- quotation -> sales order
    quotation = await sent_quotation(
        client,
        ws,
        customer["id"],
        [line(yarn["id"], qty="12000", price="3.1000", description="Combed cotton yarn Ne 30")],
        incoterm="CIF",
        incoterm_place="Hamburg",
        freight_amount="1800.00",
        insurance_amount="150.00",
    )
    accepted = await post(
        client, ws, f"{QT}/{quotation['id']}/accept", {"payment_method": "lc_sight"}, 201
    )
    so_id = accepted["sales_order"]["id"]
    await post(client, ws, f"{SO}/{so_id}/transitions", {"to": "confirmed"}, 200)

    # ---------------------------------------------------------------- shipment from the order
    shipment = await post(
        client,
        ws,
        f"/api/v1/orders/sales-orders/{so_id}/shipments",
        {"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN"},
        201,
    )
    sid = shipment["id"]
    assert (shipment["sales_order_id"], shipment["value_amount"]) == (so_id, "37200.0000")
    requirements = (await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers())).json()
    assert {"CI", "PL", "BL"} <= {d["document_type_code"] for d in requirements["documents"]}

    # ---------------------------------------------------------------- booking with cut-offs
    etd = now + timedelta(days=9)
    booking = await post(
        client,
        ws,
        f"{SHIP}/{sid}/bookings",
        {
            "carrier_id": carrier["id"],
            "forwarder_id": forwarder["id"],
            "booking_request_ref": f"REQ-{tag}",
            "vessel_name": "SYNTHETIC STAR",
            "voyage_no": "612W",
            "etd": etd.isoformat(),
            "eta": (etd + timedelta(days=21)).isoformat(),
            "si_cutoff": (etd - timedelta(days=3)).isoformat(),
            "vgm_cutoff": (etd - timedelta(days=2)).isoformat(),
            "cy_cutoff": (etd - timedelta(days=1)).isoformat(),
        },
        201,
    )
    await post(
        client,
        ws,
        f"{SHIP}/{sid}/bookings/{booking['id']}/confirm",
        {"booking_number": f"SYN{tag.upper()}"},
        200,
    )
    detail = (await client.get(f"{SHIP}/{sid}", headers=ws.headers())).json()
    assert detail["tracks"]["ops"]["state"] == "booked"  # derived from the confirmed booking

    # ---------------------------------------------------------------- documents arrive
    ci = await uploaded(
        client,
        ws,
        pdf([["COMMERCIAL INVOICE", "HS code 5205.23"]]),
        filename="ci.pdf",
        document_type_code="CI",
        shipment_id=sid,
    )
    bl = await uploaded(
        client,
        ws,
        pdf([["BILL OF LADING (DRAFT)", "HS code 5205.24"]]),
        filename="bl-draft.pdf",
        document_type_code="BL_DRAFT",
        shipment_id=sid,
    )
    for doc in (ci, bl):
        await render(ws, storage, doc["id"])
    await extract(ws, ci["id"], [item("goods.hs_code", "5205.23", "HS code 5205.23")])
    await extract(
        ws,
        bl["id"],
        [item("goods.hs_code", "5205.24", "HS code 5205.24", prompt_version="extract.bl@1")],
    )

    # ---------------------------------------------------------------- check -> discrepancy
    run = await post(client, ws, f"/api/v1/shipments/{sid}/check-runs", None, 200)
    [finding] = [d for d in run["discrepancies"] if d["field_key"] == "goods.hs_code"]
    assert finding["severity"] == "blocking"
    assert finding["subject_source"] == "BL_DRAFT"
    assert finding["subject_document_id"] == bl["id"]
    detail = (await client.get(f"{SHIP}/{sid}", headers=ws.headers())).json()
    assert detail["open_blocking_discrepancies"] == 1
    assert detail["risk_level"] == "blocking"

    # ---------------------------------------------------------------- correction request
    outcome = await post(
        client,
        ws,
        f"/api/v1/discrepancies/{finding['id']}/request-correction",
        {"recipient_party_id": forwarder["id"], "recipient_contact_ids": [contact["id"]]},
        201,
    )
    approval = outcome["approval"]
    assert outcome["route"] == "require_approval"
    assert approval["status"] == "pending"
    assert approval["automation_name"] == "Document check"
    assert approval["subject_type"] == "discrepancy"
    assert "HS code 520524 should be 520523" in approval["payload"]["body"]
    assert "\n\n\n" not in approval["payload"]["body"]
    approved = await post(client, ws, f"/api/v1/approvals/{approval['id']}/approve", {}, 200)
    assert approved["status"] == "approved"
    item_id = uuid.UUID(approved["outbox_item_id"])

    # ---------------------------------------------------------------- outbox -> Composio
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            IntegrationConnection(
                tenant_id=ws.tenant_id,
                provider="gmail",
                status="active",
                health="ok",
                composio_account_id=f"ca_{tag}",
            )
        )
    composio = FakeComposioClient()
    dispatcher = OutboxDispatcher.on_sessions(
        ws.sessions,
        ComposioOutboundSender(
            ComposioMessagingSender(composio, connection_resolver(ws.sessions)),
            SendingConnections(ws.sessions),
            SentKeyService(ws.sessions, stale_after=timedelta(minutes=5)),
        ),
        MemoryRateLimiter(),
        # A person approved it: quiet hours don't apply (ADR 0027 §6).
        settings=DispatchSettings(),
    )
    report = await dispatcher.dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    [call] = composio.executed
    assert call.slug == Tools.GMAIL_SEND_EMAIL
    assert call.arguments["recipient_email"] == contact["email"]
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        sent = await s.get(OutboxItem, item_id)
        assert sent is not None
        assert (sent.status, sent.provider_message_id) == ("sent", "msg_1")
        record = (
            await s.execute(
                select(OutboundSend).where(OutboundSend.idempotency_key == sent.idempotency_key)
            )
        ).scalar_one()
        assert record.status == "sent"
    # A second scan sends nothing more.
    assert (await dispatcher.dispatch_tenant(ws.tenant_id)).claimed == 0
    assert len(composio.executed) == 1

    # ---------------------------------------------------------------- corrected BL draft
    bl2 = await uploaded(
        client,
        ws,
        pdf([["BILL OF LADING (DRAFT) REV 1", "HS code 5205.23"]]),
        filename="bl-draft-rev1.pdf",
        document_type_code="BL_DRAFT",
        shipment_id=sid,
    )
    assert bl2["version"] == 2
    await render(ws, storage, bl2["id"])
    await extract(ws, bl2["id"], [item("goods.hs_code", "5205.23", "HS code 5205.23")])
    rerun = await post(client, ws, f"/api/v1/shipments/{sid}/check-runs", None, 200)
    assert finding["id"] in rerun["fixed_discrepancy_ids"]
    detail = (await client.get(f"{SHIP}/{sid}", headers=ws.headers())).json()
    assert detail["open_blocking_discrepancies"] == 0

    # ---------------------------------------------------------------- paperwork done -> filing
    detail = (await client.get(f"{SHIP}/{sid}", headers=ws.headers())).json()
    assert detail["tracks"]["documents"]["state"] == "in_progress"  # from the uploads
    r = await step(client, ws, sid, "regulatory", "filed")
    assert r.status_code == 409
    assert "document:CI" in r.json()["details"]["missing"]
    await post(client, ws, f"/api/v1/documents/{ci['id']}/review", {"decision": "approve"}, 200)
    requirements = (await client.get(f"{SHIP}/{sid}/requirements", headers=ws.headers())).json()
    assert "CI" not in requirements["outstanding_for_customs"]
    for code in requirements["outstanding_for_customs"]:
        await post(
            client,
            ws,
            f"{SHIP}/{sid}/requirements/{code}/waive",
            {"reason": "Synthetic demo: handled outside EximFlow"},
            200,
        )
    assert (await step(client, ws, sid, "regulatory", "filed")).status_code == 200
    for code in ("CUSTOMS_CLEARED", "SAILED"):
        await post(
            client,
            ws,
            f"{SHIP}/{sid}/milestones",
            {"code": code, "actual_at": (now - timedelta(minutes=5)).isoformat()},
            200,
        )
    detail = (await client.get(f"{SHIP}/{sid}", headers=ws.headers())).json()
    assert (detail["tracks"]["ops"]["state"], detail["phase"]) == ("sailed", "in_transit")

    # ---------------------------------------------------------------- the operations screen
    summary = (await client.get("/api/v1/operations/summary", headers=ws.headers())).json()
    # Accepting the quotation issued the PI and drafted its document (ADR 0089 amendment 1):
    # finalizing that PI is the one decision waiting.
    pending = (
        await client.get("/api/v1/approvals", params={"status": "pending"}, headers=ws.headers())
    ).json()["items"]
    assert [a["action_type"] for a in pending] == ["finalize_document"]
    assert summary["decisions"]["count"] == 1
    lines = [e["line"] for e in summary["ai_feed"]]
    assert any(line.startswith("Sent:") for line in lines)
    assert all("agent" not in line.lower() for line in lines)
