"""AC5 (ADR 0213, ADR 0210 §5.2): approvals record where they came from. Existing jobs state it
(intake from outside messages: `ai_untrusted_input`; the rule pack's missing documents and
cut-offs: `deterministic`; tracking: `external_system`; their words: our `template`), a person's
own send is `person`, and a proposal that states nothing fails closed."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, text

from app.core import clock
from app.core.approval_constants import ApprovalRoute, AutomationKey, RouteReason
from app.core.compose_constants import FollowUpKind
from app.core.constants import ActorType
from app.core.provenance import ContentProvenance, Provenance
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import PersonSendCreate
from app.services.approval_service import ApprovalService
from app.services.followups.graph import follow_up_trigger
from app.services.timer_dispatch_service import TimerDispatchService
from tests.intake_fixtures import classification
from tests.integration.approvals.conftest import (
    NOW,
    actor,
    human_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
    set_policy,
)
from tests.integration.compose.support import FOLLOW_UPS, get
from tests.integration.compose.test_follow_ups import SI_AT, _world, cutoff_chase, fire
from tests.integration.conftest import Workspace
from tests.integration.intake.support import ANNA, make_env
from tests.integration.intake.test_intake_timers import promised, registry
from tests.integration.tracking.support import activate, event, ingest, seed_shipment, subscribe
from tests.integration.tracking.support import registry as tracking_registry


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def provenance_of(ws: Workspace, **where: Any) -> list[tuple[Any, ...]]:
    clauses = " AND ".join(f"{k} = :{k}" for k in where)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        result = await s.execute(
            text(
                "SELECT action_type, trigger_provenance, content_provenance, risk_flags"
                f" FROM approvals WHERE {clauses} ORDER BY created_at"
            ),
            where,
        )
        return [tuple(r) for r in result]


async def test_ac5_cutoff_and_missing_document_reminders_are_deterministic_templates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _world(client, ws)
    await fire(ws, SI_AT - timedelta(hours=48))
    chase = await cutoff_chase(client, ws)
    [(action, trigger, content, flags)] = await provenance_of(ws, subject_id=uuid.UUID(chase["id"]))
    assert (action, trigger, content) == ("send_reminder", "deterministic", "template")
    assert "untrusted_trigger" not in flags
    assert "ai_free_text" not in flags
    # The rule pack's required documents (ADR 0210 §5.1 "deterministic triggers").
    page = await get(client, ws, f"{FOLLOW_UPS}?kind=missing_document")
    drafted = [
        f
        for f in page["items"]
        if (await get(client, ws, f"{FOLLOW_UPS}/{f['id']}"))["steps"][0]["outcome"] == "drafted"
    ]
    assert drafted
    for f in drafted:
        [(_, trigger, content, _)] = await provenance_of(ws, subject_id=uuid.UUID(f["id"]))
        assert (trigger, content) == ("deterministic", "template")


async def test_ac5_intake_commitment_follow_up_is_untrusted_input(ws: Workspace) -> None:
    env = await make_env(ws)
    check_at = await promised(env)
    with clock.frozen_at(check_at):
        report = await TimerDispatchService(ws.sessions, registry(env)).fire_due(
            env.ctx, now=clock.now()
        )
    assert report.fired == 1
    (approval,) = await env.approvals()
    assert approval.automation == AutomationKey.FOLLOW_UPS.value
    assert approval.trigger_provenance == Provenance.AI_UNTRUSTED_INPUT.value
    assert approval.content_provenance == ContentProvenance.TEMPLATE.value
    # A template reminder may follow an outside trigger (ADR 0210 §5.2): no provenance flag.
    assert "untrusted_trigger" not in approval.risk_flags


async def test_ac5_intake_acknowledgement_is_untrusted_input(ws: Workspace) -> None:
    env = await make_env(ws)
    env.harness.a.push(
        "intake_classify",
        classification(
            intent="purchase_order",
            evidence=["please find our purchase order PO No. PO-4471 attached"],
            summary="Sends purchase order PO-4471",
            facts=[],
        ),
    )
    text_ = "Dear Sir, please find our purchase order PO No. PO-4471 attached. Kindly confirm."
    outcome = await env.run(text_, sender=ANNA, subject="PO PO-4471")
    assert len(outcome.approval_ids) == 1
    (approval,) = await env.approvals()
    assert approval.trigger_provenance == Provenance.AI_UNTRUSTED_INPUT.value
    assert approval.content_provenance == ContentProvenance.TEMPLATE.value
    # A message (not a reminder) after an outside trigger always reaches a person.
    assert "untrusted_trigger" in approval.risk_flags
    assert approval.route == ApprovalRoute.REQUIRE_APPROVAL.value


async def test_ac5_tracking_buyer_update_is_external_system(ws: Workspace) -> None:
    from datetime import UTC, datetime

    at = datetime(2031, 3, 3, 8, 0, tzinfo=UTC)
    shipment = await seed_shipment(ws, at=at)
    sub = await subscribe(ws, shipment.id, tracking_registry(), at=at)
    await activate(ws, sub.id)
    sailed = at + timedelta(days=5, hours=2)
    report = await ingest(ws, sub.id, [event("DEPA", sailed)], at=sailed + timedelta(hours=1))
    assert report.drafts == 1
    [(action, trigger, content, _)] = await provenance_of(ws, subject_id=shipment.id)
    assert (action, trigger, content) == ("send_buyer_update", "external_system", "template")


async def test_ac5_a_persons_own_send_is_person(ws: Workspace) -> None:
    with clock.frozen_at(NOW):
        r = await make_recipient(ws)
        owner = await actor(ws)
        ctx = human_ctx(ws, owner)
        async with tenant_session(ctx, ws.sessions) as s:
            outcome = await ApprovalService(ctx, ApprovalRepositories.on(s)).record_person_send(
                PersonSendCreate.model_validate(
                    {
                        "action_type": "send_message",
                        "summary": "Booking details for EXP-0418",
                        "channel": "email",
                        "recipient_party_id": r.party_id,
                        "recipient_contact_ids": [r.contact_id],
                        "payload": {"subject": "EXP-0418", "body": "Hi Ravi, details below."},
                        "reasoning": {
                            "trigger": "Written by a person",
                            "reasoning": "Written by a person",
                            "if_approved": "Sent",
                        },
                    }
                ),
                owner,
                confirm_first_contact=True,
            )
    assert outcome.approval.trigger_provenance is Provenance.PERSON
    assert outcome.approval.content_provenance is ContentProvenance.PERSON
    # A person's own words are not AI text.
    assert "ai_free_text" not in outcome.approval.risk_flags


async def test_missing_provenance_fails_closed_even_with_a_permissive_policy(
    ws: Workspace,
) -> None:
    with clock.frozen_at(NOW):
        forwarder = await make_recipient(ws)
        await mark_contacted(ws, forwarder)
        await set_policy(ws)  # act_then_tell for reminders to forwarders, gate met
        stated = await propose(ws, proposal(forwarder))
        assert stated.route is ApprovalRoute.AUTO_WITH_UNDO
        unstated = await propose(
            ws, proposal(forwarder, trigger_provenance=None, content_provenance=None)
        )
        assert unstated.route is ApprovalRoute.REQUIRE_APPROVAL
        assert unstated.route_reason is RouteReason.UNTRUSTED_TRIGGER
        assert unstated.approval.trigger_provenance is None
        assert unstated.approval.content_provenance is None
        ai_worded = await propose(ws, proposal(forwarder, content_provenance="ai_text"))
        assert ai_worded.route_reason is RouteReason.AI_FREE_TEXT
        assert "ai_free_text" in ai_worded.approval.risk_flags
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        rows = list((await s.execute(select(Approval).order_by(Approval.created_at))).scalars())
    assert [a.content_provenance for a in rows] == ["template", None, "ai_text"]
    assert [a.outbox_item_id is not None for a in rows] == [True, False, False]


def test_follow_up_trigger_by_kind() -> None:
    assert follow_up_trigger(FollowUpKind.COMMITMENT) is Provenance.AI_UNTRUSTED_INPUT
    assert follow_up_trigger(FollowUpKind.CUTOFF) is Provenance.DETERMINISTIC
    assert follow_up_trigger(FollowUpKind.MISSING_DOCUMENT) is Provenance.DETERMINISTIC


async def test_a_callers_own_provenance_flags_still_route_to_a_person(ws: Workspace) -> None:
    # Review fix: only the flags `propose` derives from provenance are left to decide_route's
    # provenance checks; the same names raised by the caller are risk flags like any other.
    with clock.frozen_at(NOW):
        forwarder = await make_recipient(ws)
        await mark_contacted(ws, forwarder)
        await set_policy(ws)
        for flag in ("untrusted_trigger", "ai_free_text"):
            outcome = await propose(ws, proposal(forwarder, risk_flags=[flag]))
            assert outcome.route is ApprovalRoute.REQUIRE_APPROVAL
            assert outcome.route_reason is RouteReason.RISK_FLAGS
            assert flag in outcome.approval.risk_flags
            assert outcome.outbox_item_id is None
