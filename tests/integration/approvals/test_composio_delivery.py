"""End to end on Postgres (ADR 0040): approved approval -> outbox item -> dispatcher -> Composio
messaging sender -> channel adapter (fake Composio) -> provider message id recorded; and a worker
killed mid-send never sends twice, with only the durable sent-key record to rely on."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from pydantic import JsonValue
from sqlalchemy import select

from app.clients.channels.composio import ComposioMessagingSender
from app.clients.composio.base import ToolResult, Tools
from app.clients.composio.fake import FakeComposioClient
from app.clients.messaging.composio import ComposioOutboundSender
from app.clients.messaging.fake import SimulatedCrashError
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.constants import ActorType
from app.core.integration_constants import ConnectionHealth, ConnectionStatus
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.delivery import OutboundSend
from app.models.integration import IntegrationConnection
from app.models.outbox import OutboxItem
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ApproveRequest
from app.services.approval_service import ApprovalService
from app.services.delivery_service import SendingConnections, SentKeyService
from app.services.integration_service import connection_resolver
from app.services.outbox_dispatcher import DispatchSettings, OutboxDispatcher
from tests.integration.approvals.conftest import (
    Recipient,
    actor,
    human_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
)
from tests.integration.conftest import Workspace

LEASE = timedelta(minutes=5)


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


class CrashingComposio(FakeComposioClient):
    """Gmail accepts the message, then the worker dies before anything is recorded."""

    crash_once: bool = True

    async def execute(
        self, slug: str, *, account_id: str, arguments: dict[str, JsonValue]
    ) -> ToolResult:
        result = await super().execute(slug, account_id=account_id, arguments=arguments)
        if self.crash_once:
            self.crash_once = False
            raise SimulatedCrashError("worker killed after the provider accepted")
        return result


class CrashAfterRecord(SentKeyService):
    """The receipt is stored, then the worker dies before the outbox item is marked sent."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.crashed: list[str] = []

    async def record_sent(self, *args: object, **kwargs: object) -> str:  # type: ignore[override]
        message_id = await super().record_sent(*args, **kwargs)  # type: ignore[arg-type]
        if not self.crashed:
            self.crashed.append(message_id)
            raise SimulatedCrashError("worker killed after recording the receipt")
        return message_id


async def gmail_connection(ws: Workspace) -> uuid.UUID:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = IntegrationConnection(
            tenant_id=ws.tenant_id,
            provider="gmail",
            status=ConnectionStatus.ACTIVE.value,
            health=ConnectionHealth.OK.value,
            composio_account_id=f"ca_{uuid.uuid4().hex[:10]}",
        )
        s.add(row)
        await s.flush()
        return row.id


def dispatcher(
    ws: Workspace, composio: FakeComposioClient, keys: SentKeyService | None = None
) -> OutboxDispatcher:
    sender = ComposioOutboundSender(
        ComposioMessagingSender(composio, connection_resolver(ws.sessions)),
        SendingConnections(ws.sessions),
        keys or SentKeyService(ws.sessions, stale_after=LEASE),
    )
    return OutboxDispatcher.on_sessions(
        ws.sessions,
        sender,
        MemoryRateLimiter(),
        settings=DispatchSettings(max_attempts=3, rate_limit=100, lease=LEASE),
        rand=lambda: 0.5,
    )


async def approved_item(ws: Workspace, r: Recipient) -> uuid.UUID:
    a = (await propose(ws, proposal(r))).approval
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        read = await ApprovalService(ctx, ApprovalRepositories.on(s)).approve(
            a.id, ApproveRequest(), owner
        )
    assert read.outbox_item_id is not None
    return read.outbox_item_id


async def outbox_item(ws: Workspace, item_id: uuid.UUID) -> OutboxItem:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        found = await s.get(OutboxItem, item_id)
        assert found is not None
        return found


async def send_record(ws: Workspace, key: str) -> OutboundSend:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = (
            await s.execute(select(OutboundSend).where(OutboundSend.idempotency_key == key))
        ).scalar_one()
        return row


@pytest.fixture
async def forwarder(ws: Workspace) -> Recipient:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    return r


async def test_approved_message_goes_out_through_composio_and_is_recorded(
    ws: Workspace, forwarder: Recipient
) -> None:
    connection = await gmail_connection(ws)
    item_id = await approved_item(ws, forwarder)
    composio = FakeComposioClient()

    report = await dispatcher(ws, composio).dispatch_tenant(ws.tenant_id)

    assert report.sent == 1
    [call] = composio.executed
    assert call.slug == Tools.GMAIL_SEND_EMAIL
    assert call.arguments["recipient_email"] == forwarder.email
    assert call.arguments["subject"] == "SI for EXP-0418"
    sent = await outbox_item(ws, item_id)
    assert (sent.status, sent.provider_message_id) == ("sent", "msg_1")
    record = await send_record(ws, sent.idempotency_key)
    assert (record.status, record.provider_message_id) == ("sent", "msg_1")
    assert (record.provider, record.connection_id, record.attempts) == ("gmail", connection, 1)


async def test_without_a_connected_mailbox_the_item_fails_visibly(
    ws: Workspace, forwarder: Recipient
) -> None:
    item_id = await approved_item(ws, forwarder)
    composio = FakeComposioClient()
    report = await dispatcher(ws, composio).dispatch_tenant(ws.tenant_id)
    assert report.failed == 1
    failed = await outbox_item(ws, item_id)
    assert (failed.status, failed.last_error) == ("failed", "no_connection")
    assert composio.executed == []
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        event = (
            await s.execute(
                select(DomainEvent).where(
                    DomainEvent.subject_id == item_id, DomainEvent.type == "outbox.failed"
                )
            )
        ).scalar_one()
    assert "Integrations" in event.payload["reason"]


async def test_crash_after_the_provider_accepted_never_sends_twice(
    ws: Workspace, forwarder: Recipient
) -> None:
    await gmail_connection(ws)
    item_id = await approved_item(ws, forwarder)
    composio = CrashingComposio()

    with pytest.raises(SimulatedCrashError):
        await dispatcher(ws, composio).dispatch_tenant(ws.tenant_id)
    stuck = await outbox_item(ws, item_id)
    assert stuck.status == "dispatching"
    assert (await send_record(ws, stuck.idempotency_key)).status == "sending"

    # Before the lease ends nothing is re-claimed.
    assert (await dispatcher(ws, composio).dispatch_tenant(ws.tenant_id)).claimed == 0

    clock.advance(LEASE + timedelta(seconds=1))
    report = await dispatcher(ws, composio).dispatch_tenant(ws.tenant_id)

    assert len(composio.executed) == 1  # sent exactly once
    assert report.failed == 1
    final = await outbox_item(ws, item_id)
    assert (final.status, final.last_error) == ("failed", "delivery_unconfirmed")
    assert (await send_record(ws, final.idempotency_key)).status == "unconfirmed"
    # Later scans leave it alone.
    clock.advance(timedelta(hours=2))
    assert (await dispatcher(ws, composio).dispatch_tenant(ws.tenant_id)).claimed == 0
    assert len(composio.executed) == 1


async def test_crash_after_recording_the_receipt_replays_it(
    ws: Workspace, forwarder: Recipient
) -> None:
    await gmail_connection(ws)
    item_id = await approved_item(ws, forwarder)
    composio = FakeComposioClient()
    keys = CrashAfterRecord(ws.sessions, stale_after=LEASE)

    with pytest.raises(SimulatedCrashError):
        await dispatcher(ws, composio, keys).dispatch_tenant(ws.tenant_id)
    assert (await outbox_item(ws, item_id)).status == "dispatching"

    clock.advance(LEASE + timedelta(seconds=1))
    report = await dispatcher(ws, composio, keys).dispatch_tenant(ws.tenant_id)

    assert report.sent == 1
    assert len(composio.executed) == 1
    final = await outbox_item(ws, item_id)
    assert (final.status, final.provider_message_id) == ("sent", keys.crashed[0])
    assert final.attempts == 2


async def test_integration_disconnect_items_are_carried_out_by_the_channel_adapter(
    ws: Workspace,
) -> None:
    composio = FakeComposioClient()
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        repos = ApprovalRepositories.on(s)
        item = await repos.outbox.enqueue(
            tenant_id=ws.tenant_id,
            kind="integration.disconnect",
            payload={"connection_id": str(uuid.uuid4()), "account_id": "ca_gone"},
            idempotency_key=f"integration.disconnect:{uuid.uuid4()}",
            now=clock.now(),
        )
    d = OutboxDispatcher.on_sessions(
        ws.sessions,
        ComposioOutboundSender(
            ComposioMessagingSender(composio, connection_resolver(ws.sessions)),
            SendingConnections(ws.sessions),
            SentKeyService(ws.sessions, stale_after=LEASE),
        ),
        MemoryRateLimiter(),
        actions={
            "integration.disconnect": ComposioMessagingSender(
                composio, connection_resolver(ws.sessions)
            )
        },
    )
    report = await d.dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    assert composio.deleted == ["ca_gone"]
    done = await outbox_item(ws, item.id)
    assert done.status == "sent"
