"""Helpers for integration tests of connections, intake and the inbox (synthetic data only)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from app.clients.composio.fake import FakeComposioClient
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType, PartyRole
from app.core.integration_constants import ConnectionStatus, IntegrationProvider
from app.core.tenancy import TenantContext
from app.core.webhook_signing import composio_key, sign
from app.db.session import tenant_session
from app.models.integration import IntegrationConnection
from app.models.party import Party
from app.repositories.integration import IntegrationConnectionRepository
from app.repositories.party import PartyRepository
from app.services.intake_service import IntakeService
from tests.integration.conftest import Workspace

COMPOSIO_SECRET = "composio-integration-secret"


def ctx_of(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def make_connection(
    ws: Workspace,
    *,
    provider: IntegrationProvider = IntegrationProvider.GMAIL,
    account_id: str | None = None,
    status: ConnectionStatus = ConnectionStatus.ACTIVE,
    address: str | None = "ops@meridian-synthetic.example",
    ref: str | None = None,
) -> tuple[uuid.UUID, str]:
    account = account_id or f"ca_{uuid.uuid4().hex[:12]}"
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        conn = await IntegrationConnectionRepository(s).add(
            IntegrationConnection(
                tenant_id=ws.tenant_id,
                provider=provider.value,
                status=status.value,
                composio_account_id=account,
                account_address=address,
                provider_account_ref=ref,
            )
        )
        return conn.id, account


async def make_party(
    ws: Workspace, name: str, domains: list[str], country: str = "DE"
) -> uuid.UUID:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        party = await PartyRepository(s).add(
            Party(
                tenant_id=ws.tenant_id,
                legal_name=name,
                roles=[PartyRole.CUSTOMER.value],
                country=country,
                email_domains=domains,
                tax_ids=[],
            )
        )
        return party.id


def intake(
    ws: Workspace, storage: FakeStorage, composio: FakeComposioClient | None = None
) -> IntakeService:
    return IntakeService(ws.sessions, storage=storage, composio=composio or FakeComposioClient())


def gmail_data(
    *,
    message_id: str = "gm-1",
    thread_id: str = "th-1",
    sender: str = "Anna Keller <anna@rhein-chemie-synthetic.example>",
    subject: str = "BL draft for EXP-0418",
    text: str = "Please find the BL draft. Container CSQU3054383, Booking No. 8812345.",
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "message_id": message_id,
        "thread_id": thread_id,
        "sender": sender,
        "to": "ops@meridian-synthetic.example",
        "subject": subject,
        "message_text": text,
        "message_timestamp": "2026-11-30T09:15:00Z",
        "attachment_list": attachments or [],
        "payload": {"headers": [{"name": "Message-ID", "value": f"<{message_id}@x.example>"}]},
    }


def composio_envelope(
    account_id: str, data: dict[str, Any], *, slug: str = "GMAIL_NEW_GMAIL_MESSAGE"
) -> dict[str, Any]:
    return {
        "id": f"evt_{uuid.uuid4().hex[:10]}",
        "type": "composio.trigger.message",
        "timestamp": "2026-11-30T09:15:01Z",
        "metadata": {
            "log_id": "log_1",
            "trigger_slug": slug,
            "trigger_id": "ti_1",
            "connected_account_id": account_id,
            "auth_config_id": "ac_1",
            "user_id": "u",
        },
        "data": data,
    }


def signed(
    envelope: dict[str, Any], *, msg_id: str | None = None, at: int | None = None
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(envelope).encode()
    ts = str(at if at is not None else int(time.time()))
    mid = msg_id or f"msg_{uuid.uuid4().hex[:12]}"
    sig = sign(composio_key(COMPOSIO_SECRET), mid, ts, body)
    return body, {"webhook-id": mid, "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}"}
