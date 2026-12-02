"""The `autonomous_actions` meter (ADR 0214): an automatic approval counts once when its outbox
item is sent after the undo window; undone, person-approved and re-dispatched items do not count;
a used-up `pause` allowance routes would-be automatic actions to a person."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.clients.messaging.fake import SimulatedCrashError
from app.core import clock, copy
from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.approval_constants import ApprovalRoute, RouteReason
from app.db.session import tenant_session
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ApproveRequest
from app.services.approval_service import ApprovalService
from tests.integration.ai_usage.support import events, set_allowance, used
from tests.integration.approvals.conftest import (
    NOW,
    DispatchRig,
    Recipient,
    actor,
    human_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
    set_policy,
)
from tests.integration.conftest import Workspace

ACTIONS = Meter.AUTONOMOUS_ACTIONS
AFTER_UNDO = NOW + timedelta(seconds=31)


@pytest.fixture
async def forwarder(ws: Workspace) -> Recipient:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    return r


@pytest.fixture
def rig(ws: Workspace) -> DispatchRig:
    return DispatchRig(ws)


async def test_an_automatic_action_counts_once_when_it_is_sent(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    await set_policy(ws)
    outcome = await propose(ws, proposal(forwarder))
    assert outcome.route is ApprovalRoute.AUTO_WITH_UNDO
    assert await used(ws, ACTIONS) == 0  # inside its undo window: not yet
    with clock.frozen_at(AFTER_UNDO):
        assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).sent == 1
    with clock.frozen_at(AFTER_UNDO + timedelta(minutes=5)):
        assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).claimed == 0
    [event] = await events(ws, ACTIONS)
    assert event.quantity == 1
    assert event.subject_type == "approval"
    assert event.subject_id == outcome.approval.id
    assert event.feature == "follow_ups"
    assert event.idempotency_key == f"autonomous_actions:outbox:{outcome.outbox_item_id}"


async def test_a_crash_after_sending_still_counts_once(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    await set_policy(ws)
    await propose(ws, proposal(forwarder))
    rig.sender.crash_after_send = True
    with clock.frozen_at(AFTER_UNDO), pytest.raises(SimulatedCrashError):
        await rig.dispatcher().dispatch_tenant(ws.tenant_id)
    assert await used(ws, ACTIONS) == 0
    rig.sender.crash_after_send = False
    with clock.frozen_at(AFTER_UNDO + rig.settings.lease + timedelta(seconds=1)):
        assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).sent == 1
    assert await used(ws, ACTIONS) == 1


async def test_an_undone_action_is_not_counted(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    await set_policy(ws)
    auto = await propose(ws, proposal(forwarder))
    assert auto.outbox_item_id is not None
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        await ApprovalService(ctx, ApprovalRepositories.on(s)).undo(auto.outbox_item_id, owner)
    with clock.frozen_at(AFTER_UNDO):
        assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).claimed == 0
    assert await events(ws, ACTIONS) == []


async def test_a_person_approved_action_is_not_counted(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    asked = await propose(ws, proposal(forwarder))  # no policy: a person decides
    assert asked.route is ApprovalRoute.REQUIRE_APPROVAL
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        await ApprovalService(ctx, ApprovalRepositories.on(s)).approve(
            asked.approval.id, ApproveRequest(), owner
        )
    assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).sent == 1
    assert await events(ws, ACTIONS) == []


async def test_a_used_up_allowance_sends_automatic_actions_to_a_person(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    await set_allowance(ws, ACTIONS, 1, AllowanceBehaviour.PAUSE)
    await set_policy(ws)
    first = await propose(ws, proposal(forwarder))
    assert first.route is ApprovalRoute.AUTO_WITH_UNDO
    with clock.frozen_at(AFTER_UNDO):
        assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).sent == 1
        assert await used(ws, ACTIONS) == 1
        second = await propose(ws, proposal(forwarder, summary="Second reminder"))
    assert second.route is ApprovalRoute.REQUIRE_APPROVAL
    assert second.route_reason is RouteReason.ALLOWANCE_EXHAUSTED
    assert second.outbox_item_id is None
    assert second.approval.status == "pending"
    assert copy.ROUTE_REASON_LABELS["allowance_exhausted"].startswith("This month's allowance")
    # A person approves it: sent, and not counted as automatic.
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    with clock.frozen_at(AFTER_UNDO):
        async with tenant_session(ctx, ws.sessions) as s:
            await ApprovalService(ctx, ApprovalRepositories.on(s)).approve(
                second.approval.id, ApproveRequest(), owner
            )
        assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).sent == 1
    assert await used(ws, ACTIONS) == 1


async def test_continue_keeps_actions_automatic_and_records_overage(
    ws: Workspace, forwarder: Recipient, rig: DispatchRig
) -> None:
    await set_allowance(ws, ACTIONS, 1, AllowanceBehaviour.CONTINUE)
    await set_policy(ws)
    for n in range(2):
        with clock.frozen_at(NOW + timedelta(minutes=n)):
            outcome = await propose(ws, proposal(forwarder, summary=f"Reminder {n}"))
        assert outcome.route is ApprovalRoute.AUTO_WITH_UNDO
    with clock.frozen_at(NOW + timedelta(minutes=5)):
        assert (await rig.dispatcher().dispatch_tenant(ws.tenant_id)).sent == 2
    assert sorted(e.overage_quantity for e in await events(ws, ACTIONS)) == [0, 1]
