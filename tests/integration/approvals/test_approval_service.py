"""ApprovalService on real Postgres: routing, decisions, limits, allow-similar, expiry, undo."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core import clock
from app.core.approval_constants import (
    ActionType,
    ApprovalRoute,
    ApprovalStatus,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RouteReason,
)
from app.core.constants import ActorType, Role
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import AutonomyPolicy, Feedback
from app.models.audit import AuditLog, DomainEvent
from app.models.outbox import OutboxItem, Timer
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ApproveRequest, MessageEdits, RejectRequest
from app.schemas.auth import CurrentUser
from app.schemas.automation import PolicyConditions
from app.services.approval_service import ApprovalService
from app.services.automation_readiness_service import AutonomyGateNotMetError
from tests.integration.approvals.conftest import (
    NOW,
    Recipient,
    actor,
    ai_ctx,
    human_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
    set_limit,
    set_policy,
    settings,
)
from tests.integration.autonomy.evidence import seed_gate_evidence
from tests.integration.conftest import Workspace

DE_IBAN = "DE89 3704 0044 0532 0130 00"


async def decide(
    ws: Workspace,
    user: CurrentUser,
    approval_id: uuid.UUID,
    request: ApproveRequest | RejectRequest | None = None,
) -> ApprovalStatus:
    ctx = human_ctx(ws, user)
    async with tenant_session(ctx, ws.sessions) as s:
        service = ApprovalService(ctx, ApprovalRepositories.on(s), settings=settings())
        if isinstance(request, RejectRequest):
            return (await service.reject(approval_id, request, user)).status
        return (await service.approve(approval_id, request or ApproveRequest(), user)).status


async def rows[T](ws: Workspace, model: type[T], *conditions: object) -> list[T]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        stmt = select(model).where(*conditions)  # type: ignore[arg-type]
        return list((await s.execute(stmt)).scalars())


async def outbox_for(ws: Workspace, approval_id: uuid.UUID) -> list[OutboxItem]:
    return await rows(ws, OutboxItem, OutboxItem.approval_id == approval_id)


@pytest.fixture
async def forwarder(ws: Workspace) -> Recipient:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    return r


# ---------------------------------------------------------------- propose: routing


async def test_without_a_policy_a_proposal_waits_for_approval(
    ws: Workspace, forwarder: Recipient
) -> None:
    outcome = await propose(ws, proposal(forwarder))
    assert outcome.route is ApprovalRoute.REQUIRE_APPROVAL
    assert outcome.route_reason is RouteReason.NO_POLICY
    a = outcome.approval
    assert a.status is ApprovalStatus.PENDING
    assert a.recipient.party_name is not None
    assert a.recipient.party_name.startswith("BlueWave")
    assert a.recipient.contacts[0].id == forwarder.contact_id
    assert a.recipient.recipient_class is RecipientClass.REGULAR_FORWARDER
    assert a.automation_name == "Follow-ups"
    assert a.route_reason_label
    assert await outbox_for(ws, a.id) == []
    events = await rows(ws, DomainEvent, DomainEvent.subject_id == a.id)
    assert [e.type for e in events] == ["approval.created"]
    assert events[0].payload["line"].startswith("Suggested by AI")
    audit = await rows(ws, AuditLog, AuditLog.subject_id == a.id)
    assert [x.action for x in audit] == ["create"]


async def test_act_then_tell_policy_sends_after_the_undo_window(
    ws: Workspace, forwarder: Recipient
) -> None:
    await set_policy(ws)
    outcome = await propose(ws, proposal(forwarder))
    assert outcome.route is ApprovalRoute.AUTO_WITH_UNDO
    assert outcome.undo_until == NOW + timedelta(seconds=30)
    a = outcome.approval
    assert a.status is ApprovalStatus.APPROVED
    assert a.decided_by is None
    assert a.decided_by_policy
    [item] = await outbox_for(ws, a.id)
    assert item.id == outcome.outbox_item_id == a.outbox_item_id
    assert item.not_before == NOW + timedelta(seconds=30)
    assert item.kind == "message.send"
    assert item.idempotency_key == f"approval:{a.id}"
    assert item.payload["recipient"]["addresses"] == [forwarder.email]
    assert item.payload["respect_quiet_hours"] is True
    assert item.payload["time_zone"] == "Europe/Berlin"
    events = await rows(ws, DomainEvent, DomainEvent.subject_id == a.id)
    assert events[0].type == "approval.auto_approved"
    assert events[0].payload["line"].startswith("Done for you")


async def test_first_contact_is_never_automatic(ws: Workspace) -> None:
    fresh = await make_recipient(ws)
    await set_policy(ws)
    outcome = await propose(ws, proposal(fresh))
    assert outcome.route_reason is RouteReason.FIRST_CONTACT
    assert outcome.approval.recipient.first_contact
    assert outcome.approval.recipient.effective_class is RecipientClass.NEW_RECIPIENT
    assert "first_contact" in outcome.approval.risk_flags


async def test_low_confidence_under_ask_if_unsure_waits(
    ws: Workspace, forwarder: Recipient
) -> None:
    await set_policy(ws, level=AutonomyLevel.ASK_IF_UNSURE, threshold=Decimal("0.97"))
    outcome = await propose(ws, proposal(forwarder, confidence=Decimal("0.95")))
    assert outcome.route_reason is RouteReason.LOW_CONFIDENCE
    confident = await propose(ws, proposal(forwarder, confidence=Decimal("0.98")))
    assert confident.route is ApprovalRoute.AUTO_WITH_UNDO


async def test_policy_conditions_scope_the_party(ws: Workspace, forwarder: Recipient) -> None:
    other = await make_recipient(ws)
    await mark_contacted(ws, other)
    await set_policy(ws, conditions=PolicyConditions(party_ids=[forwarder.party_id]))
    assert (await propose(ws, proposal(forwarder))).route is ApprovalRoute.AUTO_WITH_UNDO
    outcome = await propose(ws, proposal(other))
    assert outcome.route_reason is RouteReason.CONDITIONS_NOT_MET


async def test_policy_for_another_recipient_class_does_not_apply(
    ws: Workspace,
) -> None:
    customer = await make_recipient(ws, roles=("customer",))
    await mark_contacted(ws, customer)
    await set_policy(ws)  # forwarders only
    outcome = await propose(ws, proposal(customer))
    assert outcome.route_reason is RouteReason.NO_POLICY


async def test_scanner_findings_hold_the_message(ws: Workspace, forwarder: Recipient) -> None:
    await set_policy(ws)
    data = proposal(
        forwarder,
        payload={
            "subject": "Payment",
            "body": f"Please pay to IBAN {DE_IBAN} via https://pay.evil.test",
        },
    )
    outcome = await propose(ws, data)
    a = outcome.approval
    assert outcome.route_reason is RouteReason.RISK_FLAGS
    assert {"bank_details_to_non_bank", "unexpected_link", "scan_blocked"} <= set(a.risk_flags)
    assert all("3704" not in f.excerpt for f in a.scan_findings)
    assert await outbox_for(ws, a.id) == []


async def test_caller_risk_flags_hold_the_message(ws: Workspace, forwarder: Recipient) -> None:
    await set_policy(ws)
    outcome = await propose(ws, proposal(forwarder, risk_flags=["lookalike_domain"]))
    assert outcome.route_reason is RouteReason.RISK_FLAGS


async def test_never_automatic_action_waits_even_for_purser(ws: Workspace) -> None:
    bank = await make_recipient(ws, roles=("bank",))
    outcome = await propose(
        ws,
        proposal(
            None,
            automation=AutomationKey.PURSER,
            action_type=ActionType.MOVE_MONEY,
            channel=None,
            recipient_party_id=bank.party_id,
            recipient_contact_ids=[],
            payload={"note": "Pay supplier advance"},
            money={"amount": "5000", "currency": "USD"},
        ),
    )
    assert outcome.route_reason is RouteReason.NEVER_AUTOMATIC
    assert outcome.approval.never_automatic
    assert outcome.approval.money is not None
    assert outcome.approval.recipient.recipient_class is RecipientClass.BANK


async def test_government_filing_targets_the_government_class(ws: Workspace) -> None:
    outcome = await propose(
        ws,
        proposal(
            None,
            automation=AutomationKey.COLLECTIONS,
            action_type=ActionType.GOVERNMENT_FILING,
            channel=None,
            payload={"document_id": str(uuid.uuid4())},
            target_system="government_portal",
        ),
    )
    assert outcome.approval.recipient.recipient_class is RecipientClass.GOVERNMENT


async def test_dedupe_key_makes_propose_idempotent(ws: Workspace, forwarder: Recipient) -> None:
    await set_policy(ws)
    first = await propose(ws, proposal(forwarder, dedupe_key="run-1:si"))
    again = await propose(ws, proposal(forwarder, dedupe_key="run-1:si"))
    assert first.approval.id == again.approval.id
    assert again.outbox_item_id == first.outbox_item_id
    assert again.undo_until == first.undo_until
    assert len(await outbox_for(ws, first.approval.id)) == 1


async def test_expiry_schedules_a_timer(ws: Workspace, forwarder: Recipient) -> None:
    outcome = await propose(ws, proposal(forwarder, expires_at=NOW + timedelta(hours=6)))
    timers = await rows(ws, Timer, Timer.subject_id == outcome.approval.id)
    assert [(t.kind, t.due_at) for t in timers] == [("approval.expire", NOW + timedelta(hours=6))]


async def test_proposals_already_expired_are_refused(ws: Workspace, forwarder: Recipient) -> None:
    with pytest.raises(BadRequestError):
        await propose(ws, proposal(forwarder, expires_at=NOW - timedelta(minutes=1)))


@pytest.mark.parametrize("problem", ["deleted_contact", "no_email", "foreign_contact", "no_party"])
async def test_recipients_must_be_in_master_data(ws: Workspace, problem: str) -> None:
    r = await make_recipient(ws, email=None)
    other = await make_recipient(ws)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    data = proposal(r)
    if problem == "deleted_contact":
        async with tenant_session(ctx, ws.sessions) as s:
            contact = await ApprovalRepositories.on(s).contacts.get(r.contact_id)
            assert contact is not None
            contact.archived_at = NOW
    elif problem == "no_email":
        async with tenant_session(ctx, ws.sessions) as s:
            contact = await ApprovalRepositories.on(s).contacts.get(r.contact_id)
            assert contact is not None
            contact.email = None
    elif problem == "foreign_contact":
        data = proposal(r, recipient_contact_ids=[other.contact_id])
    else:
        data = proposal(r, recipient_party_id=uuid.uuid4())
    with pytest.raises(BadRequestError):
        await propose(ws, data)


async def test_another_tenants_party_is_not_master_data(ws: Workspace, other_ws: Workspace) -> None:
    theirs = await make_recipient(other_ws)
    with pytest.raises(BadRequestError):
        await propose(ws, proposal(theirs))


def test_payloads_can_never_carry_addresses() -> None:
    for key in ("to", "email", "recipients", "iban"):
        with pytest.raises(ValidationError, match="master"):
            proposal(
                Recipient(uuid.uuid4(), uuid.uuid4(), "x@y.example"),
                payload={"body": "hi", "meta": {key: "attacker@evil.test"}},
            )


# ---------------------------------------------------------------- approve


async def test_approve_as_is_enqueues_and_learns(ws: Workspace, forwarder: Recipient) -> None:
    a = (await propose(ws, proposal(forwarder, expires_at=NOW + timedelta(hours=2)))).approval
    owner = await actor(ws)
    assert await decide(ws, owner, a.id) is ApprovalStatus.APPROVED
    [item] = await outbox_for(ws, a.id)
    assert item.not_before is None
    assert item.payload["respect_quiet_hours"] is False
    assert item.payload["message"]["body"] == a.payload["body"]
    [fb] = await rows(ws, Feedback, Feedback.subject_id == a.id)
    assert (fb.kind, fb.user_id, fb.diff) == ("approve_as_is", owner.user_id, None)
    [policy] = await rows(ws, AutonomyPolicy)
    assert policy.level == "always_ask"
    assert policy.consecutive_approved_as_is == 1
    [timer] = await rows(ws, Timer, Timer.subject_id == a.id)
    assert timer.status == "cancelled"
    types = [e.type for e in await rows(ws, DomainEvent, DomainEvent.subject_id == a.id)]
    assert sorted(types) == ["approval.approved", "approval.created"]


async def test_approve_with_edits_stores_a_structured_diff(
    ws: Workspace, forwarder: Recipient
) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    owner = await actor(ws)
    edited = ApproveRequest(
        edits=MessageEdits(
            body="Hi Ravi, could you send the SI draft for EXP-0418 by 16:00? Thanks."
        )
    )
    assert await decide(ws, owner, a.id, edited) is ApprovalStatus.EDITED_AND_APPROVED
    [item] = await outbox_for(ws, a.id)
    assert "16:00" in item.payload["message"]["body"]
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        read = await ApprovalService(ctx, ApprovalRepositories.on(s)).get(a.id)
    assert read.edit_diff is not None
    assert read.edit_diff["body"]["ops"] == [{"op": "replace", "from": "18:00?", "to": "16:00?"}]
    assert read.final_payload is not None
    assert read.payload["body"] != read.final_payload["body"]
    [fb] = await rows(ws, Feedback, Feedback.subject_id == a.id)
    assert fb.kind == "edit"
    assert fb.diff == read.edit_diff


async def test_edits_that_change_nothing_count_as_approve_as_is(
    ws: Workspace, forwarder: Recipient
) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    same = ApproveRequest(edits=MessageEdits(body=str(a.payload["body"])))
    assert await decide(ws, await actor(ws), a.id, same) is ApprovalStatus.APPROVED


async def test_edits_are_rescanned_and_blocked(ws: Workspace, forwarder: Recipient) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    bad = ApproveRequest(edits=MessageEdits(body=f"New account: IBAN {DE_IBAN}"))
    with pytest.raises(ConflictError) as info:
        await decide(ws, await actor(ws), a.id, bad)
    assert info.value.details == {"findings": ["bank_details_to_non_bank"]}
    assert await outbox_for(ws, a.id) == []


async def test_blocked_draft_cannot_be_approved_until_edited(
    ws: Workspace, forwarder: Recipient
) -> None:
    a = (
        await propose(
            ws, proposal(forwarder, payload={"body": "Pay here https://pay.evil.test now"})
        )
    ).approval
    owner = await actor(ws)
    with pytest.raises(ConflictError):
        await decide(ws, owner, a.id)
    fixed = ApproveRequest(edits=MessageEdits(body="Please pay as per the invoice."))
    assert await decide(ws, owner, a.id, fixed) is ApprovalStatus.EDITED_AND_APPROVED


async def test_edits_on_non_messages_are_refused(ws: Workspace) -> None:
    a = (
        await propose(
            ws,
            proposal(
                None,
                automation=AutomationKey.DOCUMENT_DRAFTING,
                action_type=ActionType.FINALIZE_DOCUMENT,
                channel=None,
                payload={"document_id": str(uuid.uuid4())},
            ),
        )
    ).approval
    with pytest.raises(BadRequestError):
        await decide(ws, await actor(ws), a.id, ApproveRequest(edits=MessageEdits(subject="x")))
    assert await decide(ws, await actor(ws), a.id) is ApprovalStatus.APPROVED
    [item] = await outbox_for(ws, a.id)
    assert item.kind == "approval.finalize_document"


async def test_a_decision_happens_once(ws: Workspace, forwarder: Recipient) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    owner = await actor(ws)
    await decide(ws, owner, a.id)
    with pytest.raises(ConflictError):
        await decide(ws, owner, a.id)
    with pytest.raises(ConflictError):
        await decide(ws, owner, a.id, RejectRequest(reason="late"))
    assert len(await outbox_for(ws, a.id)) == 1


async def test_unknown_approval_is_404(ws: Workspace) -> None:
    with pytest.raises(NotFoundError):
        await decide(ws, await actor(ws), uuid.uuid4())


async def test_recipient_removed_after_proposal_blocks_approval(
    ws: Workspace, forwarder: Recipient
) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        contact = await ApprovalRepositories.on(s).contacts.get(forwarder.contact_id)
        assert contact is not None
        contact.archived_at = NOW
    with pytest.raises(ConflictError):
        await decide(ws, await actor(ws), a.id)


# ---------------------------------------------------------------- approval limits


async def money_approval(ws: Workspace, amount: str = "5000", currency: str = "USD") -> uuid.UUID:
    forwarder = await make_recipient(ws)
    return (
        await propose(
            ws,
            proposal(
                None,
                automation=AutomationKey.FREIGHT_QUOTES,
                action_type=ActionType.SELECT_FREIGHT_QUOTE,
                channel=None,
                recipient_party_id=forwarder.party_id,
                payload={"quote_ref": "FQ-1"},
                money={"amount": amount, "currency": currency},
            ),
        )
    ).approval.id


async def test_owner_without_a_limit_may_approve_money(ws: Workspace) -> None:
    assert await decide(ws, await actor(ws), await money_approval(ws)) is ApprovalStatus.APPROVED


async def test_member_without_a_limit_may_not_approve_money(ws: Workspace) -> None:
    ops = await actor(ws, await ws.add_member(Role.OPS))
    with pytest.raises(PermissionDeniedError):
        await decide(ws, ops, await money_approval(ws))


@pytest.mark.parametrize(
    ("limit", "currency", "allowed"),
    [("5000", "USD", True), ("4999.99", "USD", False), ("100000", "EUR", False)],
)
async def test_member_limits(ws: Workspace, limit: str, currency: str, allowed: bool) -> None:
    finance = await actor(ws, await ws.add_member(Role.FINANCE))
    await set_limit(ws, finance, limit, currency)
    approval_id = await money_approval(ws)
    if allowed:
        assert await decide(ws, finance, approval_id) is ApprovalStatus.APPROVED
    else:
        with pytest.raises(PermissionDeniedError):
            await decide(ws, finance, approval_id)
        # A refusal changes nothing; someone with authority can still decide.
        assert await decide(ws, await actor(ws), approval_id) is ApprovalStatus.APPROVED


async def test_owner_with_a_limit_is_bound_by_it(ws: Workspace) -> None:
    owner = await actor(ws)
    await set_limit(ws, owner, "100", "USD")
    with pytest.raises(PermissionDeniedError):
        await decide(ws, owner, await money_approval(ws))


async def test_limits_do_not_apply_to_messages_or_rejections(
    ws: Workspace, forwarder: Recipient
) -> None:
    ops = await actor(ws, await ws.add_member(Role.OPS))
    a = (await propose(ws, proposal(forwarder))).approval
    assert await decide(ws, ops, a.id) is ApprovalStatus.APPROVED
    m = await money_approval(ws)
    assert await decide(ws, ops, m, RejectRequest(reason="wrong")) is ApprovalStatus.REJECTED


# ---------------------------------------------------------------- allow similar


async def test_allow_similar_creates_a_scoped_policy(
    ws: Workspace, forwarder: Recipient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)  # the gate allows the raise (ADR 0213)
    a = (await propose(ws, proposal(forwarder))).approval
    await decide(ws, await actor(ws), a.id, ApproveRequest(allow_similar=True))
    [policy] = await rows(ws, AutonomyPolicy)
    assert policy.level == "ask_if_unsure"
    assert policy.conditions == {"party_ids": [str(forwarder.party_id)]}
    assert (policy.automation, policy.action_type, policy.recipient_class) == (
        "follow_ups",
        "send_reminder",
        "regular_forwarder",
    )
    # The next similar, confident proposal runs on its own.
    nxt = await propose(ws, proposal(forwarder, confidence=Decimal("0.95")))
    assert nxt.route is ApprovalRoute.AUTO_WITH_UNDO
    # ...but not for another forwarder.
    other = await make_recipient(ws)
    await mark_contacted(ws, other)
    assert (await propose(ws, proposal(other))).route is ApprovalRoute.REQUIRE_APPROVAL
    events = await rows(ws, DomainEvent, DomainEvent.type == "autonomy_policy.updated")
    assert len(events) == 1


async def test_allow_similar_adds_parties_and_never_lowers(
    ws: Workspace, forwarder: Recipient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)  # the gate allows the raise (ADR 0213)
    other = await make_recipient(ws)
    await mark_contacted(ws, other)
    owner = await actor(ws)
    for r in (forwarder, other):
        a = (await propose(ws, proposal(r, confidence=Decimal("0.5")))).approval
        await decide(ws, owner, a.id, ApproveRequest(allow_similar=True))
    [policy] = await rows(ws, AutonomyPolicy)
    assert sorted(policy.conditions["party_ids"]) == sorted(
        [str(forwarder.party_id), str(other.party_id)]
    )
    await set_policy(ws, level=AutonomyLevel.ACT_THEN_TELL)
    a = (await propose(ws, proposal(forwarder, risk_flags=["check_me"]))).approval
    await decide(ws, owner, a.id, ApproveRequest(allow_similar=True))
    [policy] = await rows(ws, AutonomyPolicy)
    assert policy.level == "act_then_tell"


@pytest.mark.parametrize("role", [Role.OPS, Role.FINANCE])
async def test_allow_similar_needs_owner_or_admin(
    ws: Workspace, forwarder: Recipient, role: Role
) -> None:
    member = await actor(ws, await ws.add_member(role))
    a = (await propose(ws, proposal(forwarder))).approval
    with pytest.raises(PermissionDeniedError):
        await decide(ws, member, a.id, ApproveRequest(allow_similar=True))
    assert await outbox_for(ws, a.id) == []


async def test_admin_may_allow_similar(
    ws: Workspace, forwarder: Recipient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await seed_gate_evidence(ws, monkeypatch, tmp_path)  # the gate allows the raise (ADR 0213)
    admin = await actor(ws, await ws.add_member(Role.ADMIN))
    a = (await propose(ws, proposal(forwarder))).approval
    assert await decide(ws, admin, a.id, ApproveRequest(allow_similar=True)) is (
        ApprovalStatus.APPROVED
    )


async def test_allow_similar_is_refused_for_never_automatic(ws: Workspace) -> None:
    approval_id = await money_approval(ws)
    owner = await actor(ws)
    # move_money is never automatic (400); select_freight_quote has no autonomy gate, so it can't
    # be raised either (409 autonomy_gate_not_met, ADR 0210 §5.1).
    bank = await make_recipient(ws, roles=("bank",))
    move = (
        await propose(
            ws,
            proposal(
                None,
                automation=AutomationKey.PURSER,
                action_type=ActionType.MOVE_MONEY,
                channel=None,
                recipient_party_id=bank.party_id,
                payload={"note": "advance"},
                money={"amount": "10", "currency": "USD"},
            ),
        )
    ).approval
    with pytest.raises(BadRequestError):
        await decide(ws, owner, move.id, ApproveRequest(allow_similar=True))
    with pytest.raises(AutonomyGateNotMetError) as refused:
        await decide(ws, owner, approval_id, ApproveRequest(allow_similar=True))
    assert refused.value.details is not None
    assert refused.value.details["missing"] == ["gate: none for this action and recipient class"]
    # Nothing was decided: the approval still waits and no policy was raised.
    assert await decide(ws, owner, approval_id) is ApprovalStatus.APPROVED
    assert all(p.level == "always_ask" for p in await rows(ws, AutonomyPolicy))


async def test_allow_similar_without_gate_evidence_is_refused_and_changes_nothing(
    ws: Workspace, forwarder: Recipient
) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    with pytest.raises(AutonomyGateNotMetError) as refused:
        await decide(ws, await actor(ws), a.id, ApproveRequest(allow_similar=True))
    assert refused.value.details is not None
    assert refused.value.details["code"] == "autonomy_gate_not_met"
    assert "samples: 0 of 30" in refused.value.details["missing"]
    assert await rows(ws, AutonomyPolicy) == []
    assert await outbox_for(ws, a.id) == []


async def test_allow_similar_is_refused_for_government(ws: Workspace) -> None:
    a = (
        await propose(
            ws,
            proposal(
                None,
                automation=AutomationKey.DOCUMENT_DRAFTING,
                action_type=ActionType.GOVERNMENT_FILING,
                channel=None,
                payload={"document_id": str(uuid.uuid4())},
            ),
        )
    ).approval
    with pytest.raises(BadRequestError):
        await decide(ws, await actor(ws), a.id, ApproveRequest(allow_similar=True))


# ---------------------------------------------------------------- reject + earned autonomy


async def test_reject_records_reason_and_feedback(ws: Workspace, forwarder: Recipient) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    owner = await actor(ws)
    assert await decide(ws, owner, a.id, RejectRequest(reason="Already chased by phone")) is (
        ApprovalStatus.REJECTED
    )
    [fb] = await rows(ws, Feedback, Feedback.subject_id == a.id)
    assert (fb.kind, fb.reason) == ("reject", "Already chased by phone")
    assert await outbox_for(ws, a.id) == []
    [policy] = await rows(ws, AutonomyPolicy)
    assert policy.rejected_total == 1
    assert policy.last_rejection_at is not None


async def test_earned_autonomy_suggests_but_never_raises(
    ws: Workspace, forwarder: Recipient
) -> None:
    owner = await actor(ws)
    for _ in range(3):  # raise_after=3 in the test settings
        a = (await propose(ws, proposal(forwarder))).approval
        await decide(ws, owner, a.id)
    [policy] = await rows(ws, AutonomyPolicy)
    assert policy.level == "always_ask"
    assert policy.consecutive_approved_as_is == 3
    # Still asks: suggestions are never applied automatically.
    nxt = await propose(ws, proposal(forwarder))
    assert nxt.route_reason is RouteReason.ALWAYS_ASK


# ---------------------------------------------------------------- expiry


async def test_expired_approvals_cannot_be_approved_and_timers_expire_them(
    ws: Workspace, forwarder: Recipient
) -> None:
    a = (await propose(ws, proposal(forwarder, expires_at=NOW + timedelta(hours=1)))).approval
    owner = await actor(ws)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    with clock.frozen_at(NOW + timedelta(hours=1, seconds=1)):
        with pytest.raises(ConflictError):
            await decide(ws, owner, a.id)
        async with tenant_session(ctx, ws.sessions) as s:
            assert await ApprovalService(ctx, ApprovalRepositories.on(s)).expire_due() == 1
        async with tenant_session(ctx, ws.sessions) as s:
            service = ApprovalService(ctx, ApprovalRepositories.on(s))
            assert (await service.get(a.id)).status is ApprovalStatus.EXPIRED
            assert await service.expire_due() == 0
            assert await service.expire(a.id) is False
    [timer] = await rows(ws, Timer, Timer.subject_id == a.id)
    assert timer.status == "fired"
    types = {e.type for e in await rows(ws, DomainEvent, DomainEvent.subject_id == a.id)}
    assert "approval.expired" in types


async def test_expire_before_due_does_nothing(ws: Workspace, forwarder: Recipient) -> None:
    a = (await propose(ws, proposal(forwarder, expires_at=NOW + timedelta(hours=1)))).approval
    ctx = ai_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        service = ApprovalService(ctx, ApprovalRepositories.on(s))
        assert await service.expire(a.id) is False
        assert await service.expire_due() == 0


# ---------------------------------------------------------------- undo


async def undo(ws: Workspace, user: CurrentUser, item_id: uuid.UUID) -> ApprovalStatus | None:
    ctx = human_ctx(ws, user)
    async with tenant_session(ctx, ws.sessions) as s:
        result = await ApprovalService(ctx, ApprovalRepositories.on(s)).undo(item_id, user)
    assert result.outbox_item.status == "cancelled"
    return result.approval_status


async def test_undo_inside_the_window_cancels(ws: Workspace, forwarder: Recipient) -> None:
    await set_policy(ws)
    outcome = await propose(ws, proposal(forwarder))
    assert outcome.outbox_item_id is not None
    owner = await actor(ws)
    with clock.frozen_at(NOW + timedelta(seconds=29)):
        assert await undo(ws, owner, outcome.outbox_item_id) is ApprovalStatus.CANCELLED
    [fb] = await rows(ws, Feedback, Feedback.subject_id == outcome.approval.id)
    assert (fb.kind, fb.reason) == ("reject", "undone")
    [policy] = await rows(ws, AutonomyPolicy)
    assert policy.rejected_total == 1
    with pytest.raises(ConflictError):
        await undo(ws, owner, outcome.outbox_item_id)


async def test_undo_after_the_window_is_refused(ws: Workspace, forwarder: Recipient) -> None:
    await set_policy(ws)
    outcome = await propose(ws, proposal(forwarder))
    assert outcome.outbox_item_id is not None
    with clock.frozen_at(NOW + timedelta(seconds=30)), pytest.raises(ConflictError):
        await undo(ws, await actor(ws), outcome.outbox_item_id)


async def test_human_approved_items_have_no_undo(ws: Workspace, forwarder: Recipient) -> None:
    a = (await propose(ws, proposal(forwarder))).approval
    owner = await actor(ws)
    await decide(ws, owner, a.id)
    [item] = await outbox_for(ws, a.id)
    with pytest.raises(ConflictError):
        await undo(ws, owner, item.id)


async def test_undo_unknown_item_is_404(ws: Workspace) -> None:
    with pytest.raises(NotFoundError):
        await undo(ws, await actor(ws), uuid.uuid4())
