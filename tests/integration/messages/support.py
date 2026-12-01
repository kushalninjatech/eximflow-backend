"""Synthetic parties, contacts, conversations and messages for the messaging tests."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.message import Message, MessageAttachment, MessageKey, MessageThread
from tests.integration.conftest import Workspace

API = "/api/v1"


def system(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def ok(r: httpx.Response, status: int = 200) -> Any:
    assert r.status_code == status, r.text
    return r.json()


@dataclass(frozen=True)
class Buyer:
    party: str
    email_contact: str
    whatsapp_contact: str
    no_email_contact: str


async def buyer(
    client: httpx.AsyncClient, ws: Workspace, *, roles: list[str] | None = None
) -> Buyer:
    tag = uuid.uuid4().hex[:6]
    party = await ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": f"Rhein Synthetic Chemie {tag}",
                "roles": roles or ["customer"],
                "country": "DE",
                "email_domains": ["rhein-synthetic.example"],
            },
            headers=ws.headers(),
        ),
        201,
    )
    pid = party["id"]

    async def contact(body: dict[str, Any]) -> str:
        made = await ok(
            await client.post(f"{API}/parties/{pid}/contacts", json=body, headers=ws.headers()),
            201,
        )
        return str(made["id"])

    return Buyer(
        party=pid,
        email_contact=await contact(
            {
                "name": "Anna Buyer",
                "email": f"anna.{tag}@rhein-synthetic.example",
                "is_primary": True,
            }
        ),
        whatsapp_contact=await contact(
            {"name": "Jonas Buyer", "whatsapp": f"+4915100{int(tag, 16) % 100000:05d}"}
        ),
        no_email_contact=await contact({"name": "Phone Only", "phone": "+4940123456"}),
    )


async def shipment(client: httpx.AsyncClient, ws: Workspace, customer: str) -> dict[str, Any]:
    return await ok(
        await client.post(
            f"{API}/shipments",
            json={
                "customer_id": customer,
                "destination_country": "DE",
                "origin_country": "IN",
                "pol": "INNSA",
                "pod": "DEHAM",
                "incoterm": "FOB",
                "incoterm_place": "Nhava Sheva",
                "payment_method": "advance",
            },
            headers=ws.headers(),
        ),
        201,
    )


async def thread(
    ws: Workspace,
    *,
    party_id: str | None,
    shipment_id: str | None = None,
    channel: str = "email",
    from_address: str = "anna@rhein-synthetic.example",
    text: str = "Please send the shipping documents.",
    at: datetime | None = None,
    storage: FakeStorage | None = None,
    attachment: tuple[str, str, bytes] | None = None,
    attachment_risk: str | None = None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    """(thread id, inbound message id, attachment id) — inserted as ingest would."""
    when = at or clock.now()
    provider = "whatsapp" if channel == "whatsapp" else "gmail"
    async with tenant_session(system(ws), ws.sessions) as s:
        t = MessageThread(
            tenant_id=ws.tenant_id,
            channel=channel,
            provider=provider,
            external_thread_id=f"thr-{uuid.uuid4().hex[:10]}",
            subject="Shipping documents" if channel == "email" else None,
            participants=[from_address],
            party_id=uuid.UUID(party_id) if party_id else None,
            shipment_id=uuid.UUID(shipment_id) if shipment_id else None,
            link_status="linked" if shipment_id else "needs_linking",
            message_count=1,
            last_message_at=when,
            last_message_preview=text[:280],
        )
        s.add(t)
        await s.flush()
        body_key = None
        if storage is not None:
            body_key = f"messages/{provider}/{uuid.uuid4().hex}/body.txt"
            await storage.put(system(ws), body_key, text.encode(), "text/plain")
        m = Message(
            tenant_id=ws.tenant_id,
            thread_id=t.id,
            channel=channel,
            provider=provider,
            direction="inbound",
            provider_message_id=f"pm-{uuid.uuid4().hex}",
            from_address=from_address,
            from_name="Anna Buyer",
            to_addresses=["ops@meridian-synthetic.example"],
            subject=t.subject,
            sent_at=when,
            created_at=when,
            preview=text[:280],
            body_text_key=body_key,
            attachment_count=1 if attachment else 0,
        )
        s.add(m)
        await s.flush()
        s.add(
            MessageKey(
                tenant_id=ws.tenant_id,
                provider=provider,
                provider_message_id=m.provider_message_id,
                message_id=m.id,
                message_created_at=when,
            )
        )
        attachment_id = None
        if attachment is not None:
            name, mime, data = attachment
            key = None
            if storage is not None and data:
                key = f"attachments/{uuid.uuid4().hex}"
                await storage.put(system(ws), key, data, mime)
            a = MessageAttachment(
                tenant_id=ws.tenant_id,
                message_id=m.id,
                thread_id=t.id,
                filename=name,
                mime_type=mime,
                size_bytes=len(data),
                storage_key=key,
                risk_reason=attachment_risk,
            )
            s.add(a)
            await s.flush()
            attachment_id = a.id
        return t.id, m.id, attachment_id


def later(minutes: int = 2) -> datetime:
    return clock.now() + timedelta(minutes=minutes)
