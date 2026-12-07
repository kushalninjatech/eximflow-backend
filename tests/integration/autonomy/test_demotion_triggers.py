"""Demotion triggers besides "report wrong" (#30, ADR 0210 §5.3, ADR 0459): a person's reject
with a critical code, and the outbound scanner blocking a message a policy would have sent on its
own, at `propose` and again at dispatch. Routing and results for people stay exactly as before."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.approval_constants import (
    ApprovalRoute,
    AutonomyLevel,
    RecipientClass,
    RejectReasonCode,
    RouteReason,
)
from app.db.session import tenant_session
from app.models.notification import Notification
from app.models.outbox import OutboxItem
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ApproveRequest, ProposalCreate, RejectRequest
from app.services.approval_service import ApprovalService
from tests.integration.ai_usage.support import set_allowance, used
from tests.integration.approvals.conftest import (
    NOW,
    DispatchRig,
    actor,
    human_ctx,
    proposal,
    propose,
    set_policy,
)
from tests.integration.autonomy.test_report_wrong import (
    automatic,
    contacted,
    events,
    policy,
    sys_ctx,
)
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.usefixtures("frozen")

DE_IBAN = "DE89 3704 0044 0532 0130 00"
BLOCKED_BODY = f"Please pay to IBAN {DE_IBAN} via https://pay.evil.test"


async def reject(ws: Workspace, approval_id: uuid.UUID, code: RejectReasonCode | None) -> str:
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        read = await ApprovalService(ctx, ApprovalRepositories.on(s)).reject(
            approval_id, RejectRequest(reason="Not like this", reason_code=code), owner
        )
    return read.status.value


async def held(ws: Workspace, data: ProposalCreate) -> uuid.UUID:
    """A proposal under a raised policy that still waits for a person (a caller's risk flag)."""
    outcome = await propose(ws, data)
    assert outcome.route_reason is RouteReason.RISK_FLAGS
    return outcome.approval.id


def flagged(r: object) -> ProposalCreate:
    return proposal(r, risk_flags=["untrusted_context"])  # type: ignore[arg-type]


async def state(ws: Workspace, cls: RecipientClass) -> tuple[str, object, object]:
    p = await policy(ws, cls)
    return p.level, p.demoted_at, p.demoted_reason


# ---------------------------------------------------------------- AC5


async def test_ac5_critical_reject_demotes(ws: Workspace) -> None:
    forwarder = await contacted(ws)
    await set_policy(ws)
    raised = (AutonomyLevel.ACT_THEN_TELL.value, None, None)

    # No code, or a non-critical one: exactly as today.
    assert await reject(ws, await held(ws, flagged(forwarder)), None) == "rejected"
    assert await reject(ws, await held(ws, flagged(forwarder)), RejectReasonCode.TONE) == (
        "rejected"
    )
    assert await state(ws, RecipientClass.REGULAR_FORWARDER) == raised
    assert await events(ws, "automation.demoted") == []

    # A critical code lowers the exact policy.
    approval_id = await held(ws, flagged(forwarder))
    assert await reject(ws, approval_id, RejectReasonCode.WRONG_RECORD) == "rejected"
    lowered = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert (lowered.level, lowered.demoted_at, lowered.demoted_reason) == (
        AutonomyLevel.ALWAYS_ASK.value,
        NOW,
        "critical_error",
    )
    [ev] = await events(ws, "automation.demoted")
    assert ev.subject_id == lowered.id
    assert ev.payload["reason"] == "critical_error"
    assert ev.payload["reason_code"] == "wrong_record"
    assert ev.payload["approval_id"] == str(approval_id)

    # Under an always_ask policy a critical reject does nothing beyond today's reject.
    pending = await propose(ws, proposal(forwarder))
    assert pending.route_reason is RouteReason.ALWAYS_ASK
    assert await reject(ws, pending.approval.id, RejectReasonCode.WRONG_FACT) == "rejected"
    assert len(await events(ws, "automation.demoted")) == 1
    again = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert (again.version, again.demoted_at) == (lowered.version, lowered.demoted_at)


# ---------------------------------------------------------------- AC6


async def test_ac6_scan_block_demotes_at_propose_and_dispatch(ws: Workspace) -> None:
    forwarder = await contacted(ws)
    supplier = await contacted(ws, roles=("supplier",))
    customer = await contacted(ws, roles=("customer",))
    await set_policy(ws)
    await set_policy(ws, recipient_class=RecipientClass.SUPPLIER)
    blocked = {"subject": "Payment", "body": BLOCKED_BODY}

    # A blocked message that would not have run on its own anyway (a caller's flag, or no
    # policy for its class) demotes nothing.
    not_auto = await propose(ws, proposal(supplier, payload=blocked, risk_flags=["chat_draft"]))
    assert not_auto.route_reason is RouteReason.RISK_FLAGS
    no_policy = await propose(ws, proposal(customer, payload=blocked))
    assert no_policy.route_reason is RouteReason.RISK_FLAGS
    assert await events(ws, "automation.demoted") == []
    assert (await policy(ws, RecipientClass.SUPPLIER)).level == AutonomyLevel.ACT_THEN_TELL.value

    # At propose: routed to a person exactly as before, and the policy is lowered.
    outcome = await propose(ws, proposal(forwarder, payload=blocked))
    assert outcome.route is ApprovalRoute.REQUIRE_APPROVAL
    assert outcome.route_reason is RouteReason.RISK_FLAGS
    assert outcome.outbox_item_id is None
    assert "scan_blocked" in outcome.approval.risk_flags
    lowered = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert (lowered.level, lowered.demoted_at, lowered.demoted_reason) == (
        AutonomyLevel.ALWAYS_ASK.value,
        NOW,
        "scan_blocked",
    )
    [ev] = await events(ws, "automation.demoted")
    assert ev.subject_id == lowered.id
    assert (ev.payload["reason"], ev.payload["reason_code"]) == ("scan_blocked", None)
    # Linked to the held message.
    assert ev.payload["approval_id"] == str(outcome.approval.id)

    # At dispatch: a person-approved item blocked by the re-scan fails and demotes nothing.
    person = await propose(ws, flagged(supplier))
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        read = await ApprovalService(ctx, ApprovalRepositories.on(s)).approve(
            person.approval.id, ApproveRequest(), owner
        )
    assert read.outbox_item_id is not None
    # An automatic item to the supplier, inside its undo window.
    auto = await automatic(ws, supplier)
    assert auto.outbox_item_id is not None
    for item_id in (read.outbox_item_id, auto.outbox_item_id):
        await tamper(ws, item_id)

    rig = DispatchRig(ws)
    report = await rig.dispatcher().dispatch_tenant(ws.tenant_id)
    assert report.outcomes == {read.outbox_item_id: "failed"}
    assert (await item(ws, read.outbox_item_id)).last_error == "blocked"
    assert (await policy(ws, RecipientClass.SUPPLIER)).level == AutonomyLevel.ACT_THEN_TELL.value
    assert len(await events(ws, "automation.demoted")) == 1

    # After the undo window the automatic item is re-scanned: failed as before, policy lowered.
    with clock.frozen_at(NOW + timedelta(minutes=1)):
        report = await rig.dispatcher().dispatch_tenant(ws.tenant_id)
    assert report.outcomes == {auto.outbox_item_id: "failed"}
    assert (await item(ws, auto.outbox_item_id)).last_error == "blocked"
    assert rig.sender.delivered == {}
    supplier_policy = await policy(ws, RecipientClass.SUPPLIER)
    assert (supplier_policy.level, supplier_policy.demoted_reason) == (
        AutonomyLevel.ALWAYS_ASK.value,
        "scan_blocked",
    )
    dispatched = [
        e for e in await events(ws, "automation.demoted") if e.subject_id == supplier_policy.id
    ]
    assert len(dispatched) == 1
    assert dispatched[0].payload["approval_id"] == str(auto.approval.id)
    # The system lowered it: the owner (an admin, not the actor) is told.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        notes = list(
            (
                await s.execute(
                    select(Notification).where(
                        Notification.kind == "automation_demoted",
                        Notification.subject_id == supplier_policy.id,
                    )
                )
            ).scalars()
        )
    assert [n.recipient_id for n in notes] == [ws.owner_id]


async def tamper(ws: Workspace, item_id: uuid.UUID) -> None:
    """Change the message after it was approved, so the dispatcher's re-scan blocks it."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await s.get(OutboxItem, item_id)
        assert row is not None
        row.payload = {
            **row.payload,
            "message": {"body": "Pay at https://evil.test/pay", "attachments": []},
        }


async def item(ws: Workspace, item_id: uuid.UUID) -> OutboxItem:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        found = await s.get(OutboxItem, item_id)
        assert found is not None
        return found


async def test_ac6_scan_block_with_the_allowance_paused_does_not_demote(ws: Workspace) -> None:
    """This month's automatic-actions allowance is used up and the workspace pauses (ADR 0214):
    a blocked message would have waited for a person anyway, so its policy stays."""
    forwarder = await contacted(ws)
    await set_allowance(ws, Meter.AUTONOMOUS_ACTIONS, 1, AllowanceBehaviour.PAUSE)
    await set_policy(ws)
    first = await automatic(ws, forwarder)
    assert first.outbox_item_id is not None
    after_undo = NOW + timedelta(seconds=31)
    with clock.frozen_at(after_undo):
        assert (await DispatchRig(ws).dispatcher().dispatch_tenant(ws.tenant_id)).sent == 1
        assert await used(ws, Meter.AUTONOMOUS_ACTIONS) == 1
        # Unblocked, it would be held for the allowance; blocked, it is held as before.
        paused = await propose(ws, proposal(forwarder, summary="Paused reminder"))
        assert paused.route_reason is RouteReason.ALLOWANCE_EXHAUSTED
        outcome = await propose(
            ws, proposal(forwarder, payload={"subject": "Payment", "body": BLOCKED_BODY})
        )
    assert outcome.route_reason is RouteReason.RISK_FLAGS
    assert outcome.outbox_item_id is None
    assert await state(ws, RecipientClass.REGULAR_FORWARDER) == (
        AutonomyLevel.ACT_THEN_TELL.value,
        None,
        None,
    )
    assert await events(ws, "automation.demoted") == []
