"""Ingest on real Postgres: idempotency, threading, screening, holds, references, attachments."""

from __future__ import annotations

import base64
import json

from sqlalchemy import func, select

from app.clients.composio.base import ToolResult, Tools
from app.clients.composio.fake import FakeComposioClient
from app.clients.storage.base import tenant_key
from app.clients.storage.fake import FakeStorage
from app.core.integration_constants import (
    ConnectionStatus,
    IntegrationProvider,
    LinkStatus,
    RiskFlag,
)
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.message import Message, MessageAttachment, MessageKey, MessageThread
from app.services.intake.normalize import normalize
from tests.integration.conftest import Workspace
from tests.integration.inbox_support import (
    composio_envelope,
    ctx_of,
    gmail_data,
    intake,
    make_connection,
    make_party,
)


async def count(ws: Workspace, model: type[object]) -> int:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(model))).scalar_one())  # type: ignore[arg-type]


async def thread_of(ws: Workspace) -> MessageThread:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        return (await s.execute(select(MessageThread))).scalar_one()


async def test_same_message_twice_creates_one_message(ws: Workspace) -> None:
    storage = FakeStorage()
    conn_id, account = await make_connection(ws)
    service = intake(ws, storage)
    msg = normalize(IntegrationProvider.GMAIL, gmail_data())

    first = await service.ingest(ctx_of(ws), msg, connection_id=conn_id, account_id=account)
    second = await service.ingest(ctx_of(ws), msg, connection_id=conn_id, account_id=account)

    assert first.duplicate is False
    assert second.duplicate is True
    assert await count(ws, Message) == 1
    assert await count(ws, MessageKey) == 1
    thread = await thread_of(ws)
    assert thread.message_count == 1


async def test_ingest_stores_body_refs_and_thread_fields(ws: Workspace) -> None:
    storage = FakeStorage()
    conn_id, account = await make_connection(ws)
    party_id = await make_party(
        ws, "Rhein Chemie Synthetic GmbH", ["rhein-chemie-synthetic.example"]
    )
    outcome = await intake(ws, storage).ingest(
        ctx_of(ws),
        normalize(IntegrationProvider.GMAIL, gmail_data()),
        connection_id=conn_id,
        account_id=account,
    )
    assert outcome.flags == ()
    assert outcome.held is False
    thread = await thread_of(ws)
    assert thread.party_id == party_id
    assert thread.link_status == LinkStatus.NEEDS_LINKING.value
    assert thread.participants == [
        "anna@rhein-chemie-synthetic.example",
        "ops@meridian-synthetic.example",
    ]
    assert {(r["kind"], r["value"]) for r in thread.candidate_refs} == {
        ("internal", "EXP-0418"),
        ("container", "CSQU3054383"),
        ("booking", "8812345"),
    }
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        message = (await s.execute(select(Message))).scalar_one()
        events = (await s.execute(select(DomainEvent.type))).scalars().all()
    assert message.preview.startswith("Please find the BL draft")
    assert message.body_text_key is not None
    assert message.headers == {"message-id": "<gm-1@x.example>"}
    stored, _ = storage.objects[tenant_key(ctx_of(ws), message.body_text_key)]
    assert stored.decode().startswith("Please find the BL draft")
    assert "inbox.message_received" in events


async def test_messages_in_one_provider_thread_share_a_thread(ws: Workspace) -> None:
    storage = FakeStorage()
    conn_id, account = await make_connection(ws)
    service = intake(ws, storage)
    for i in range(3):
        data = gmail_data(message_id=f"gm-{i}", text=f"Invoice No. {7000 + i}")
        await service.ingest(
            ctx_of(ws),
            normalize(IntegrationProvider.GMAIL, data),
            connection_id=conn_id,
            account_id=account,
        )
    other = gmail_data(message_id="gm-x", thread_id="th-2")
    await service.ingest(
        ctx_of(ws),
        normalize(IntegrationProvider.GMAIL, other),
        connection_id=conn_id,
        account_id=account,
    )
    assert await count(ws, MessageThread) == 2
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        thread = (
            await s.execute(select(MessageThread).where(MessageThread.external_thread_id == "th-1"))
        ).scalar_one()
    assert thread.message_count == 3
    assert {r["value"] for r in thread.candidate_refs if r["kind"] == "invoice"} == {
        "7000",
        "7001",
        "7002",
    }


async def test_lookalike_bank_change_is_held_audited_and_not_linked_to_the_party(
    ws: Workspace,
) -> None:
    storage = FakeStorage()
    conn_id, account = await make_connection(ws)
    await make_party(ws, "Jeddah Home Decor Synthetic", ["jeddahhomedecor.example"])
    data = gmail_data(
        message_id="gm-fraud",
        sender="Accounts <accounts@jeddah-homedecor.example>",
        subject="URGENT: updated bank details",
        text="Please remit today to our new bank account. Invoice No. 4512.",
    )
    outcome = await intake(ws, storage).ingest(
        ctx_of(ws),
        normalize(IntegrationProvider.GMAIL, data),
        connection_id=conn_id,
        account_id=account,
    )
    assert outcome.held is True
    assert set(outcome.flags) == {
        RiskFlag.LOOKALIKE_DOMAIN,
        RiskFlag.BANK_DETAIL_CHANGE,
        RiskFlag.URGENCY_PRESSURE,
    }
    thread = await thread_of(ws)
    assert thread.held is True
    assert thread.hold_reason == RiskFlag.LOOKALIKE_DOMAIN.value
    assert thread.party_id is None
    assert {d["flag"] for d in thread.risk_details} == {f.value for f in outcome.flags}
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        audits = (
            (await s.execute(select(AuditLog.summary).where(AuditLog.subject_id == thread.id)))
            .scalars()
            .all()
        )
        events = (
            (await s.execute(select(DomainEvent.type).where(DomainEvent.subject_id == thread.id)))
            .scalars()
            .all()
        )
    assert "Conversation held for review" in audits
    assert "inbox.thread_held" in events


async def test_bank_change_from_the_real_party_is_held(ws: Workspace) -> None:
    conn_id, account = await make_connection(ws)
    await make_party(ws, "Rhein Chemie Synthetic GmbH", ["rhein-chemie-synthetic.example"])
    data = gmail_data(text="Our bank details have been changed, please use the attached letter.")
    outcome = await intake(ws, FakeStorage()).ingest(
        ctx_of(ws),
        normalize(IntegrationProvider.GMAIL, data),
        connection_id=conn_id,
        account_id=account,
    )
    assert outcome.held is True
    assert outcome.flags == (RiskFlag.BANK_DETAIL_CHANGE,)


async def test_attachments_are_fetched_content_addressed_and_screened(ws: Workspace) -> None:
    storage = FakeStorage()
    composio = FakeComposioClient()
    pdf = b"%PDF-1.7 synthetic"
    composio.push(
        Tools.GMAIL_GET_ATTACHMENT,
        ToolResult(successful=True, data={"data": base64.b64encode(pdf).decode()}),
        ToolResult(successful=False, data={}, error="nope"),
    )
    conn_id, account = await make_connection(ws)
    data = gmail_data(
        attachments=[
            {"filename": "BL draft.pdf", "mimeType": "application/pdf", "attachmentId": "a1"},
            {
                "filename": "invoice.pdf.exe",
                "mimeType": "application/x-msdownload",
                "attachmentId": "a2",
            },
        ]
    )
    outcome = await intake(ws, storage, composio).ingest(
        ctx_of(ws),
        normalize(IntegrationProvider.GMAIL, data),
        connection_id=conn_id,
        account_id=account,
    )
    assert outcome.held is True
    assert RiskFlag.RISKY_ATTACHMENT in outcome.flags
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        atts = (
            (await s.execute(select(MessageAttachment).order_by(MessageAttachment.filename)))
            .scalars()
            .all()
        )
    stored = {a.filename: a for a in atts}
    pdf_row = stored["BL draft.pdf"]
    assert pdf_row.sha256 is not None
    assert pdf_row.storage_key is not None
    assert pdf_row.storage_key.endswith(pdf_row.sha256)
    assert storage.objects[tenant_key(ctx_of(ws), pdf_row.storage_key)][0] == pdf
    assert stored["invoice.pdf.exe"].storage_key is None
    assert stored["invoice.pdf.exe"].risk_reason == "document name hiding a program"
    assert [c.arguments["attachment_id"] for c in composio.executed] == ["a1", "a2"]


async def test_outlook_event_fetches_the_full_message(ws: Workspace) -> None:
    composio = FakeComposioClient()
    composio.push(
        Tools.OUTLOOK_GET_MESSAGE,
        ToolResult(
            successful=True,
            data={
                "id": "AAMk-1",
                "conversationId": "conv-1",
                "subject": "Booking confirmation",
                "from": {"emailAddress": {"address": "booking@line-synthetic.example"}},
                "body": {"contentType": "text", "content": "Booking No. HAM2412001 confirmed"},
            },
        ),
    )
    conn_id, account = await make_connection(ws, provider=IntegrationProvider.OUTLOOK)
    event = normalize(IntegrationProvider.OUTLOOK, {"id": "AAMk-1", "event_type": "created"})
    outcome = await intake(ws, FakeStorage(), composio).ingest(
        ctx_of(ws), event, connection_id=conn_id, account_id=account
    )
    assert outcome.duplicate is False
    thread = await thread_of(ws)
    assert thread.external_thread_id == "conv-1"
    assert thread.candidate_refs[0]["value"] == "HAM2412001"


async def test_whatsapp_forwarded_messages_each_start_a_thread(ws: Workspace) -> None:
    conn_id, account = await make_connection(ws, provider=IntegrationProvider.WHATSAPP, ref="pn-1")
    service = intake(ws, FakeStorage())
    for i in range(2):
        data = {
            "messages": [
                {
                    "from": "919820012345",
                    "id": f"wamid.{i}",
                    "timestamp": "1796030100",
                    "type": "text",
                    "text": {"body": f"PO No. 44{i}1 is confirmed"},
                    "context": {"forwarded": True},
                }
            ]
        }
        await service.ingest(
            ctx_of(ws),
            normalize(IntegrationProvider.WHATSAPP, data),
            connection_id=conn_id,
            account_id=account,
        )
    assert await count(ws, MessageThread) == 2
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        messages = (await s.execute(select(Message))).scalars().all()
    assert all(m.is_forwarded and m.forwarded_by == "+919820012345" for m in messages)


async def test_ingest_event_reads_the_stored_webhook(ws: Workspace) -> None:
    storage = FakeStorage()
    conn_id, account = await make_connection(ws)
    envelope = composio_envelope(account, gmail_data(message_id="gm-stored"))
    await storage.put(
        ctx_of(ws), "webhooks/composio/e1.json", json.dumps(envelope).encode(), "application/json"
    )
    outcome = await intake(ws, storage).ingest_event(
        ctx_of(ws), event_key="webhooks/composio/e1.json", connection_id=conn_id
    )
    assert outcome.message_id is not None


async def test_ingest_event_for_a_disconnected_connection_does_nothing(ws: Workspace) -> None:
    storage = FakeStorage()
    conn_id, account = await make_connection(ws, status=ConnectionStatus.DISCONNECTED)
    envelope = composio_envelope(account, gmail_data())
    await storage.put(
        ctx_of(ws), "webhooks/composio/e2.json", json.dumps(envelope).encode(), "application/json"
    )
    outcome = await intake(ws, storage).ingest_event(
        ctx_of(ws), event_key="webhooks/composio/e2.json", connection_id=conn_id
    )
    assert outcome.message_id is None
    assert await count(ws, Message) == 0


async def test_same_provider_message_id_in_two_tenants_is_two_messages(
    ws: Workspace, other_ws: Workspace
) -> None:
    for w in (ws, other_ws):
        conn_id, account = await make_connection(w)
        outcome = await intake(w, FakeStorage()).ingest(
            ctx_of(w),
            normalize(IntegrationProvider.GMAIL, gmail_data()),
            connection_id=conn_id,
            account_id=account,
        )
        assert outcome.duplicate is False
    assert await count(ws, Message) == 1
    assert await count(other_ws, Message) == 1
