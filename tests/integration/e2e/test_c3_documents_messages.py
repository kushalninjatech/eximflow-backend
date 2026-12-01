"""C3 exit check (SCOPE_OF_WORK §8): "the full export document set generated, finalised and
emailed from the shipment" — with AI switched off, over HTTP only.

On a shipment with data: generate the commercial invoice, packing list, bill of exchange and bank
covering letter → change one invoice value by hand (logged) → finalise all four → revise the
invoice once with a reason (v2; v1 stays locked) → send the set to the buyer's contact with a
message template → the message is in the shipment's communication log and an outbox item waits
carrying the sender's approval. A recipient that isn't in master data is refused.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import func, select

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.outbox import OutboxItem
from tests.integration.compose.support import world
from tests.integration.conftest import Workspace

API = "/api/v1"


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


async def test_c3_documents_finalised_revised_and_emailed_from_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # AI off for the whole workspace: everything below is the manual path.
    await call(client, ws, "PUT", "/ai/features/all", {"enabled": False})
    w = await world(client, ws, lc_amount="25000,00")
    sid = w.shipment["id"]
    buyer_contact = await call(
        client,
        ws,
        "POST",
        f"/parties/{w.customer}/contacts",
        {"name": "Greta Einkauf", "email": "greta@rhein-synthetic.example", "is_primary": True},
        status=201,
    )

    # 1. The document set, generated from the shipment's master data.
    docs: dict[str, dict[str, Any]] = {}
    for doc_type in ("CI", "PL", "DRAFT", "BANK_COVER"):
        docs[doc_type] = await call(
            client,
            ws,
            "POST",
            "/documents/generate",
            {"type": doc_type, "shipment_id": sid},
            status=201,
        )
        assert docs[doc_type]["status"] == "proposed", docs[doc_type]["findings"]

    # 2. One invoice value changed by hand, logged with who, when and old -> new.
    ci_id = docs["CI"]["document_id"]
    data = await client.get(f"{API}/documents/{ci_id}/data", headers=ws.headers())
    changed = await call(
        client,
        ws,
        "PUT",
        f"/documents/{ci_id}/data",
        {"overrides": {"master.lines.0.marks": "RSC/HAM/1-100 MADE IN INDIA"}, "reason": "Marks"},
        headers={"If-Match": data.headers["etag"]},
    )
    [entry] = changed["history"]
    assert entry["path"] == "master.lines.0.marks"
    assert (entry["old_value"], entry["new_value"]) == (
        "RSC/HAM/1-100",
        "RSC/HAM/1-100 MADE IN INDIA",
    )
    assert entry["changed_by"] == str(ws.owner_id)

    # 3. Finalise all four.
    for doc_type, gen in docs.items():
        result = await call(client, ws, "POST", f"/documents/{gen['document_id']}/finalize")
        assert result["document"]["status"] == "issued", doc_type
        assert result["document"]["locked_at"] is not None
        approval = await call(client, ws, "GET", f"/approvals/{gen['approval_id']}")
        assert approval["status"] == "approved"
        assert approval["decided_by"] == str(ws.owner_id)

    # 4. Revise the invoice once, with a reason: version 2; version 1 stays locked.
    revision = await call(
        client,
        ws,
        "POST",
        f"/documents/{ci_id}/revise",
        {"reason": "Buyer asked for the PO date on the invoice"},
        status=201,
    )
    ci_v2 = revision["document"]
    assert ci_v2["version"] == 2
    assert ci_v2["revision_reason"] == "Buyer asked for the PO date on the invoice"
    assert revision["generated_document"]["doc_number"] == docs["CI"]["doc_number"]
    v1 = await call(client, ws, "GET", f"/documents/{ci_id}")
    assert v1["is_current"] is False
    assert v1["locked_at"] is not None
    v2_data = await call(client, ws, "GET", f"/documents/{ci_v2['id']}/data")
    assert v2_data["data"]["master"]["lines"][0]["marks"] == "RSC/HAM/1-100 MADE IN INDIA"
    versions = await call(client, ws, "GET", f"/documents/{ci_v2['id']}/versions")
    assert [(v["version"], v["locked_at"] is not None) for v in versions] == [(2, False), (1, True)]
    await call(client, ws, "POST", f"/documents/{ci_v2['id']}/finalize")

    # 5. A message template for the documents cover.
    template = await call(
        client,
        ws,
        "POST",
        "/message-templates",
        {
            "name": "Documents to buyer",
            "purpose": "document_cover",
            "subject_type": "shipment",
            "subject_template": "Shipping documents for {{ shipment.ref }}",
            "body_template": (
                "Dear {{ contact.name }},\n\nplease find attached the documents for shipment "
                "{{ shipment.ref }} on {{ shipment.vessel }} {{ shipment.voyage }}.\n\n"
                "Kind regards,\n{{ company.name }}"
            ),
        },
        status=201,
    )
    preview = await call(
        client,
        ws,
        "POST",
        f"/message-templates/{template['id']}/render",
        {"subject_type": "shipment", "subject_id": sid, "contact_id": buyer_contact["id"]},
    )
    assert preview["missing"] == []
    assert "SYNTHETIC STAR 026W" in preview["body"]

    # 6. A recipient that isn't in master data is refused: a raw address, or another party's
    #    contact under the buyer's name.
    attachments = [
        ci_v2["id"],
        docs["PL"]["document_id"],
        docs["DRAFT"]["document_id"],
        docs["BANK_COVER"]["document_id"],
    ]
    message = {
        "subject_type": "shipment",
        "subject_id": sid,
        "channel": "email",
        "party_id": w.customer,
        "contact_ids": [buyer_contact["id"]],
        "template_id": template["id"],
        "document_ids": attachments,
        "confirm_first_contact": True,
    }
    await call(
        client,
        ws,
        "POST",
        "/messages",
        {**message, "to": ["greta@rhein-synthetic.example"]},
        status=422,
    )
    refused = await call(
        client,
        ws,
        "POST",
        "/messages",
        {**message, "contact_ids": [w.contacts["anna"]]},
        status=422,
    )
    assert refused["details"]["code"] == "recipient_not_found"

    # 7. Sent: in the shipment's log, an outbox item waiting with the sender's approval.
    sent = await call(client, ws, "POST", "/messages", message, status=201)
    assert sent["subject"] == f"Shipping documents for {w.shipment['ref']}"
    assert [a["document_id"] for a in sent["attachments"]] == attachments
    assert sent["status"] == "queued"
    log = await call(client, ws, "GET", f"/messages?subject_type=shipment&subject_id={sid}")
    assert [e["id"] for e in log["items"]] == [sent["id"]]
    approval = await call(client, ws, "GET", f"/approvals/{sent['approval_id']}")
    assert approval["status"] == "approved"
    assert approval["sent_by_person"] is True
    assert approval["decided_by"] == str(ws.owner_id)
    assert approval["action_type"] == "send_document"
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        item = (
            await s.execute(
                select(OutboxItem).where(OutboxItem.id == uuid.UUID(sent["outbox_item_id"]))
            )
        ).scalar_one()
        ai_runs = (await s.execute(select(func.count()).select_from(AIRun))).scalar_one()
    assert item.status == "pending"
    assert item.kind == "message.send"
    assert item.approval_id == uuid.UUID(sent["approval_id"])
    assert item.payload["recipient"]["contact_ids"] == [buyer_contact["id"]]
    assert item.payload["message"]["attachments"] == attachments
    # AI was off: no model was asked anything.
    assert ai_runs == 0
