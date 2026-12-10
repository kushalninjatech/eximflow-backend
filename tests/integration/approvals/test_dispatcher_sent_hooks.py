"""Outbox post-send hooks on real Postgres (#746, ADR 0750): a hook registered for an approval's
subject type runs once, in the `mark_sent` transaction, after the approved message is delivered;
a failing hook never un-sends the message."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import pytest
from sqlalchemy import select, update

from app.clients.messaging.base import MessagingError
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.audit import DomainEvent
from app.models.outbox import OutboxItem
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ApproveRequest
from app.services.approval_service import ApprovalService
from app.services.outbox_dispatcher import DispatchReport, OutboxDispatcher, _Ready
from app.services.outbox_handlers import SentHookRegistry
from tests.integration.approvals.conftest import (
    DispatchRig,
    Recipient,
    actor,
    human_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
)
from tests.integration.conftest import Workspace

TEST_SUBJECT = "test_subject"
HOOK_EVENT = "test.sent_hook_ran"


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def item(ws: Workspace, item_id: uuid.UUID) -> OutboxItem:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        found = await s.get(OutboxItem, item_id)
        assert found is not None
        return found


async def events(ws: Workspace, type_: str) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == type_)
        return list((await s.execute(stmt)).scalars())


async def approved_document(
    ws: Workspace, r: Recipient, subject_type: str | None = TEST_SUBJECT
) -> tuple[uuid.UUID, uuid.UUID]:
    """A human-approved `send_document` message about a `subject_type` subject, in the outbox."""
    data = proposal(
        r,
        automation=AutomationKey.DOCUMENT_DRAFTING,
        action_type=ActionType.SEND_DOCUMENT,
        summary="Commercial invoice for EXP-0418",
        subject_type=subject_type,
        subject_id=uuid.uuid4() if subject_type else None,
    )
    a = (await propose(ws, data)).approval
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        read = await ApprovalService(ctx, ApprovalRepositories.on(s)).approve(
            a.id, ApproveRequest(), owner
        )
    assert read.outbox_item_id is not None
    return a.id, read.outbox_item_id


@dataclass
class Call:
    approval_id: uuid.UUID
    subject_type: str | None
    item_id: uuid.UUID
    item_status: str
    committed_status: str


@dataclass
class RecordingHook:
    """Writes a row (an event) through `repos`, and records what it saw."""

    ws: Workspace
    fail: bool = False
    calls: list[Call] = field(default_factory=list)

    async def __call__(
        self, ctx: TenantContext, repos: ApprovalRepositories, approval: Approval, it: OutboxItem
    ) -> None:
        # What other transactions see right now: not yet committed means we run inside the
        # `mark_sent` transaction.
        async with tenant_session(sys_ctx(self.ws), self.ws.sessions) as other:
            outside = await other.get(OutboxItem, it.id)
            assert outside is not None
            committed = outside.status
        self.calls.append(Call(approval.id, approval.subject_type, it.id, it.status, committed))
        await repos.events.append(
            ctx,
            type=HOOK_EVENT,
            subject_type=TEST_SUBJECT,
            subject_id=approval.subject_id,
            payload={"item_id": str(it.id)},
        )
        if self.fail:
            raise RuntimeError("hook bug")


@pytest.fixture
async def forwarder(ws: Workspace) -> Recipient:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    return r


@pytest.fixture
def rig(ws: Workspace) -> DispatchRig:
    return DispatchRig(ws)


def dispatcher(rig: DispatchRig, hooks: SentHookRegistry) -> OutboxDispatcher:
    return OutboxDispatcher.on_sessions(
        rig.ws.sessions,
        rig.sender,
        rig.limiter,
        settings=rig.settings,
        rand=lambda: 0.5,
        sent_hooks=hooks,
    )


def registry_with(hook: RecordingHook, subject_type: str = TEST_SUBJECT) -> SentHookRegistry:
    hooks = SentHookRegistry()
    hooks.register(subject_type, hook)
    return hooks


# ---------------------------------------------------------------- AC1


async def test_ac1_hook_runs_once_in_the_mark_sent_transaction(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    hook = RecordingHook(ws)
    approval_id, item_id = await approved_document(ws, forwarder)
    report = await dispatcher(rig, registry_with(hook)).dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    assert len(hook.calls) == 1
    call = hook.calls[0]
    assert (call.approval_id, call.subject_type, call.item_id) == (
        approval_id,
        TEST_SUBJECT,
        item_id,
    )
    # The hook saw the item already marked sent, while other transactions still saw it
    # dispatching: the same, not yet committed, transaction as `mark_sent`.
    assert call.item_status == "sent"
    assert call.committed_status == "dispatching"
    # The row the hook wrote was committed with the delivery.
    assert (await item(ws, item_id)).status == "sent"
    written = await events(ws, HOOK_EVENT)
    assert [e.payload["item_id"] for e in written] == [str(item_id)]
    assert await events(ws, "outbox.sent_hook_failed") == []


# ---------------------------------------------------------------- AC2


async def test_ac2_a_second_dispatch_does_not_run_the_hook_again(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    hook = RecordingHook(ws)
    _, item_id = await approved_document(ws, forwarder)
    d = dispatcher(rig, registry_with(hook))
    captured: list[_Ready] = []
    deliver = d._deliver

    async def spy(ctx: TenantContext, ready: _Ready, report: DispatchReport) -> None:
        captured.append(ready)
        await deliver(ctx, ready, report)

    d._deliver = spy  # type: ignore[method-assign]
    assert (await d.dispatch_tenant(ws.tenant_id)).sent == 1
    # A second run claims nothing.
    assert (await d.dispatch_tenant(ws.tenant_id)).claimed == 0
    # Replaying the same delivery (a worker that lost its lease): `mark_sent` returns nothing,
    # so the hook is skipped.
    replay = DispatchReport()
    await deliver(sys_ctx(ws), captured[0], replay)
    assert replay.sent == 0
    assert len(hook.calls) == 1
    assert len(await events(ws, HOOK_EVENT)) == 1
    assert (await item(ws, item_id)).status == "sent"


# ---------------------------------------------------------------- AC3


async def test_ac3_a_failing_hook_never_unsends_and_is_recorded(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    hook = RecordingHook(ws, fail=True)
    approval_id, item_id = await approved_document(ws, forwarder)
    report = await dispatcher(rig, registry_with(hook)).dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    assert len(hook.calls) == 1
    sent = await item(ws, item_id)
    assert sent.status == "sent"
    assert sent.provider_message_id is not None
    # The hook's own write was rolled back with its savepoint; the delivery's were not.
    assert await events(ws, HOOK_EVENT) == []
    assert [e.subject_id for e in await events(ws, "outbox.sent")] == [item_id]
    failed = await events(ws, "outbox.sent_hook_failed")
    assert len(failed) == 1
    assert failed[0].subject_id == item_id
    assert failed[0].payload["item_id"] == str(item_id)
    assert failed[0].payload["approval_id"] == str(approval_id)
    assert failed[0].payload["subject_type"] == TEST_SUBJECT
    assert failed[0].payload["error"] == "RuntimeError"
    # Not retried: nothing left to dispatch.
    assert (await dispatcher(rig, registry_with(hook)).dispatch_tenant(ws.tenant_id)).claimed == 0
    assert len(hook.calls) == 1


# ---------------------------------------------------------------- AC4


async def test_ac4_subject_type_without_a_hook_behaves_as_before(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    hook = RecordingHook(ws)
    _, other_id = await approved_document(ws, forwarder, subject_type="other_subject")
    _, none_id = await approved_document(ws, forwarder, subject_type=None)
    report = await dispatcher(rig, registry_with(hook)).dispatch_tenant(ws.tenant_id)
    assert report.sent == 2
    assert hook.calls == []
    for item_id in (other_id, none_id):
        assert (await item(ws, item_id)).status == "sent"
    assert sorted(str(e.subject_id) for e in await events(ws, "outbox.sent")) == sorted(
        [str(other_id), str(none_id)]
    )
    assert await events(ws, HOOK_EVENT) == []
    assert await events(ws, "outbox.sent_hook_failed") == []


async def test_ac4_message_without_an_approval_runs_no_hook(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    hook = RecordingHook(ws)
    _, item_id = await approved_document(ws, forwarder)
    # Its envelope names no approval (like a member notification email).
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await s.get(OutboxItem, item_id)
        assert row is not None
        payload = {k: v for k, v in row.payload.items() if k != "approval_id"}
        await s.execute(update(OutboxItem).where(OutboxItem.id == item_id).values(payload=payload))
    report = await dispatcher(rig, registry_with(hook)).dispatch_tenant(ws.tenant_id)
    assert report.sent == 1
    assert hook.calls == []
    assert (await item(ws, item_id)).status == "sent"
    assert await events(ws, HOOK_EVENT) == []


# ---------------------------------------------------------------- AC6


@pytest.mark.parametrize("retryable", [True, False])
async def test_ac6_a_failed_send_does_not_run_the_hook(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig, retryable: bool
) -> None:
    hook = RecordingHook(ws)
    _, item_id = await approved_document(ws, forwarder)
    rig.sender.fail_next = [MessagingError("invalid_recipient", retryable=retryable)]
    report = await dispatcher(rig, registry_with(hook)).dispatch_tenant(ws.tenant_id)
    assert report.sent == 0
    assert (report.retried, report.failed) == ((1, 0) if retryable else (0, 1))
    assert hook.calls == []
    assert (await item(ws, item_id)).status == ("pending" if retryable else "failed")
    assert await events(ws, HOOK_EVENT) == []
