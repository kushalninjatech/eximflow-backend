"""Approval routing and earned autonomy (pure). The safety core: written to fail closed."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.approval_constants import (
    ACTIONS,
    AUTOMATION_ACTIONS,
    LEVEL_LADDER,
    NEVER_AUTOMATIC,
    SENSITIVE_RECIPIENT_CLASSES,
    ActionType,
    ApprovalRoute,
    AutomationKey,
    AutonomyLevel,
    FeedbackKind,
    RecipientClass,
    RouteReason,
    action_spec,
    may_propose,
)
from app.core.autonomy import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    ActionView,
    EarnedStats,
    PolicyView,
    RecipientView,
    classify_recipient,
    conditions_match,
    decide_route,
    effective_recipient_class,
    policy_violation,
    record_decision,
    suggest_level,
)
from app.core.autonomy_gates import GATES, gate_allows
from app.core.provenance import ContentProvenance, Provenance

AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
PARTY = uuid.UUID("01890000-0000-7000-8000-000000000001")


def action(
    t: ActionType = ActionType.SEND_REMINDER,
    *,
    automation: AutomationKey = AutomationKey.FOLLOW_UPS,
    channel: str | None = "email",
    party: uuid.UUID | None = PARTY,
    amount: Decimal | None = None,
    currency: str | None = None,
    trigger: Provenance | None = Provenance.DETERMINISTIC,
    content: ContentProvenance | None = ContentProvenance.TEMPLATE,
) -> ActionView:
    # Routing tests state where the action came from (ADR 0213): a deterministic trigger and our
    # own template. Unstated provenance fails closed (see the provenance tests below).
    return ActionView(automation, t, channel, party, amount, currency, trigger, content)


def policy(
    level: AutonomyLevel = AutonomyLevel.ACT_THEN_TELL,
    *,
    t: ActionType = ActionType.SEND_REMINDER,
    automation: AutomationKey = AutomationKey.FOLLOW_UPS,
    cls: RecipientClass = RecipientClass.REGULAR_FORWARDER,
    threshold: Decimal | None = None,
    conditions: dict[str, object] | None = None,
) -> PolicyView:
    return PolicyView(automation, t, cls, level, threshold, conditions or {})


FORWARDER = RecipientView(RecipientClass.REGULAR_FORWARDER)


# ---------------------------------------------------------------- catalogue


def test_never_automatic_set_is_exactly_the_brief() -> None:
    assert {a.value for a in NEVER_AUTOMATIC} == {
        "move_money",
        "change_bank_details",
        "government_filing",
        "accept_lc_amendment",
        "change_buyer_commitment",
        "delete_data",
        # What the AI learned is used only after a person confirms it (§11.2, ADR 0058).
        "confirm_memory",
        "adopt_rule",
        # Submitting an LC application commits the credit line (ADR 0397, #349).
        "submit_lc_application",
        "accept_lc_discrepancies",  # Waiving discrepant LC documents commits payment (#350).
        # A booking request commits freight; confirming a party's AI system address decides who
        # we exchange data with (ADR 0268, #138).
        "submit_booking_request",
        "verify_agent_endpoint",
        # Sending a scheduled report to outside recipients is a standing approval a person
        # gives (#264, owner decision option A).
        "approve_report_schedule",
    }


def test_every_action_has_a_spec_and_never_automatic_actions_are_not_messages() -> None:
    assert set(ACTIONS) == set(ActionType)
    for spec in ACTIONS.values():
        assert spec.never_automatic == (spec.type in NEVER_AUTOMATIC)
        if spec.never_automatic:
            assert not spec.sends_message


def test_outbox_kinds() -> None:
    assert action_spec(ActionType.SEND_REMINDER).outbox_kind == "message.send"
    assert action_spec(ActionType.FINALIZE_DOCUMENT).outbox_kind == "approval.finalize_document"
    assert action_spec(ActionType.SEND_DOCUMENT).editable_fields == {
        "subject",
        "body",
        "attachments",
    }
    assert action_spec(ActionType.MOVE_MONEY).editable_fields == frozenset()


def test_money_actions_are_flagged() -> None:
    money = {t for t, s in ACTIONS.items() if s.affects_money}
    assert ActionType.MOVE_MONEY in money
    assert ActionType.SEND_REMINDER not in money


def test_automations_propose_only_their_actions() -> None:
    assert may_propose(AutomationKey.FOLLOW_UPS, ActionType.SEND_REMINDER)
    assert not may_propose(AutomationKey.FOLLOW_UPS, ActionType.MOVE_MONEY)
    assert AUTOMATION_ACTIONS[AutomationKey.PURSER] == frozenset(ActionType)
    assert set(AUTOMATION_ACTIONS) == set(AutomationKey)


# ---------------------------------------------------------------- decide_route: each rule


def test_matching_act_then_tell_policy_runs_automatically() -> None:
    d = decide_route(action(), policy(), None, [], FORWARDER)
    assert d.route is ApprovalRoute.AUTO_WITH_UNDO
    assert d.reason is RouteReason.POLICY_ALLOWS
    assert d.automatic


@pytest.mark.parametrize("t", sorted(NEVER_AUTOMATIC))
def test_never_automatic_actions_always_ask_even_with_a_policy(t: ActionType) -> None:
    d = decide_route(
        action(t, automation=AutomationKey.PURSER),
        policy(t=t, automation=AutomationKey.PURSER),
        Decimal("1"),
        [],
        FORWARDER,
    )
    assert d.route is ApprovalRoute.REQUIRE_APPROVAL
    assert d.reason is RouteReason.NEVER_AUTOMATIC


def test_first_contact_always_asks() -> None:
    d = decide_route(
        action(), policy(), Decimal("1"), [], RecipientView(RecipientClass.REGULAR_FORWARDER, True)
    )
    assert d.reason is RouteReason.FIRST_CONTACT


@pytest.mark.parametrize("cls", sorted(SENSITIVE_RECIPIENT_CLASSES))
def test_sensitive_recipients_always_ask(cls: RecipientClass) -> None:
    d = decide_route(action(), policy(cls=cls), Decimal("1"), [], RecipientView(cls))
    assert d.reason is RouteReason.SENSITIVE_RECIPIENT


def test_risk_flags_always_ask() -> None:
    d = decide_route(action(), policy(), Decimal("1"), ["unexpected_link"], FORWARDER)
    assert d.reason is RouteReason.RISK_FLAGS


def test_no_policy_asks() -> None:
    assert decide_route(action(), None, Decimal("1"), [], FORWARDER).reason is RouteReason.NO_POLICY


@pytest.mark.parametrize(
    "mismatch",
    [
        {"t": ActionType.SEND_MESSAGE},
        {"automation": AutomationKey.SMART_INBOX},
        {"cls": RecipientClass.CUSTOMER},
    ],
)
def test_policy_for_another_action_class_or_automation_asks(mismatch: dict[str, object]) -> None:
    d = decide_route(action(), policy(**mismatch), Decimal("1"), [], FORWARDER)  # type: ignore[arg-type]
    assert d.reason is RouteReason.POLICY_MISMATCH


def test_always_ask_policy_asks() -> None:
    d = decide_route(action(), policy(AutonomyLevel.ALWAYS_ASK), Decimal("1"), [], FORWARDER)
    assert d.reason is RouteReason.ALWAYS_ASK


@pytest.mark.parametrize(
    ("confidence", "threshold", "automatic"),
    [
        (None, None, False),
        (Decimal("0.89"), None, False),
        (DEFAULT_CONFIDENCE_THRESHOLD, None, True),
        (Decimal("0.95"), Decimal("0.97"), False),
        (Decimal("0.97"), Decimal("0.97"), True),
    ],
)
def test_ask_if_unsure_uses_the_threshold(
    confidence: Decimal | None, threshold: Decimal | None, automatic: bool
) -> None:
    d = decide_route(
        action(),
        policy(AutonomyLevel.ASK_IF_UNSURE, threshold=threshold),
        confidence,
        [],
        FORWARDER,
    )
    assert d.automatic is automatic
    if not automatic:
        assert d.reason is RouteReason.LOW_CONFIDENCE


def test_act_then_tell_with_a_threshold_still_needs_confidence() -> None:
    p = policy(threshold=Decimal("0.8"))
    assert not decide_route(action(), p, None, [], FORWARDER).automatic
    assert decide_route(action(), p, Decimal("0.8"), [], FORWARDER).automatic


def test_conditions_not_met_asks() -> None:
    p = policy(conditions={"channels": ["whatsapp"]})
    assert decide_route(action(), p, None, [], FORWARDER).reason is RouteReason.CONDITIONS_NOT_MET


# ---------------------------------------------------------------- conditions


@pytest.mark.parametrize(
    ("conditions", "view", "ok"),
    [
        ({}, action(), True),
        ({"channels": ["EMAIL", "whatsapp"]}, action(), True),
        ({"channels": ["whatsapp"]}, action(), False),
        ({"channels": "email"}, action(), False),
        ({"channels": ["email"]}, action(channel=None), False),
        ({"party_ids": [str(PARTY)]}, action(), True),
        ({"party_ids": [str(uuid.uuid4())]}, action(), False),
        ({"party_ids": [str(PARTY)]}, action(party=None), False),
        ({"max_amount": "100", "currency": "USD"}, action(), True),
        (
            {"max_amount": "100", "currency": "usd"},
            action(amount=Decimal("100"), currency="USD"),
            True,
        ),
        (
            {"max_amount": "100", "currency": "USD"},
            action(amount=Decimal("100.01"), currency="USD"),
            False,
        ),
        (
            {"max_amount": "100", "currency": "USD"},
            action(amount=Decimal("1"), currency="EUR"),
            False,
        ),
        ({"max_amount": "abc", "currency": "USD"}, action(), False),
        ({"max_amount": "NaN", "currency": "USD"}, action(), False),
        ({"max_amount": 100, "currency": "USD"}, action(), False),
        ({"max_amount": "100"}, action(), False),
        ({"unknown_key": True}, action(), False),
    ],
)
def test_conditions_fail_closed(conditions: dict[str, object], view: ActionView, ok: bool) -> None:
    assert conditions_match(conditions, view) is ok


# ---------------------------------------------------------------- property-based


@st.composite
def routing_inputs(
    draw: st.DrawFn,
) -> tuple[ActionView, PolicyView | None, Decimal | None, list[str], RecipientView]:
    t = draw(st.sampled_from(sorted(ActionType)))
    automation = draw(st.sampled_from(sorted(AutomationKey)))
    cls = draw(st.sampled_from(sorted(RecipientClass)))
    view = ActionView(
        automation,
        t,
        draw(st.sampled_from(["email", "whatsapp", None])),
        draw(st.sampled_from([PARTY, None])),
        draw(st.none() | st.decimals(min_value=0, max_value=10**6, places=2)),
        draw(st.sampled_from([None, "USD", "EUR"])),
        draw(st.none() | st.sampled_from(sorted(Provenance))),
        draw(st.none() | st.sampled_from(sorted(ContentProvenance))),
    )
    p = None
    if draw(st.booleans()):
        p = PolicyView(
            draw(st.sampled_from([automation, *AutomationKey])),
            draw(st.sampled_from([t, *ActionType])),
            draw(st.sampled_from([cls, *RecipientClass])),
            draw(st.sampled_from(sorted(AutonomyLevel))),
            draw(st.none() | st.decimals(min_value=0, max_value=1, places=4)),
            draw(
                st.sampled_from(
                    [
                        {},
                        {"channels": ["email"]},
                        {"party_ids": [str(PARTY)]},
                        {"max_amount": "500", "currency": "USD"},
                        {"surprise": 1},
                    ]
                )
            ),
        )
    confidence = draw(st.none() | st.decimals(min_value=0, max_value=1, places=4))
    flags = draw(
        st.lists(st.sampled_from(["first_contact", "unexpected_link", "fraud"]), max_size=2)
    )
    recipient = RecipientView(cls, draw(st.booleans()))
    return view, p, confidence, flags, recipient


@given(routing_inputs())
def test_property_automatic_only_with_an_exact_permissive_policy(
    inputs: tuple[ActionView, PolicyView | None, Decimal | None, list[str], RecipientView],
) -> None:
    view, p, confidence, flags, recipient = inputs
    d = decide_route(view, p, confidence, flags, recipient)
    if not d.automatic:
        assert d.route is ApprovalRoute.REQUIRE_APPROVAL
        return
    # Automatic implies every safety condition held.
    assert p is not None
    assert view.action_type not in NEVER_AUTOMATIC
    assert not recipient.first_contact
    assert recipient.recipient_class not in SENSITIVE_RECIPIENT_CLASSES
    assert not flags
    assert (p.automation, p.action_type, p.recipient_class) == (
        view.automation,
        view.action_type,
        recipient.recipient_class,
    )
    assert p.level is not AutonomyLevel.ALWAYS_ASK
    assert gate_allows(view.action_type, recipient.recipient_class, p.level)
    assert view.content_provenance is ContentProvenance.TEMPLATE
    assert view.trigger_provenance is not None
    assert conditions_match(p.conditions, view)
    if p.level is AutonomyLevel.ASK_IF_UNSURE:
        assert confidence is not None
        assert confidence >= (p.confidence_threshold or DEFAULT_CONFIDENCE_THRESHOLD)


@given(routing_inputs())
def test_property_never_automatic_is_never_automatic(
    inputs: tuple[ActionView, PolicyView | None, Decimal | None, list[str], RecipientView],
) -> None:
    view, p, confidence, flags, recipient = inputs
    if view.action_type in NEVER_AUTOMATIC:
        assert not decide_route(view, p, confidence, flags, recipient).automatic


# ---------------------------------------------------------------- provenance and gates (ADR 0213)


def test_missing_trigger_provenance_fails_closed() -> None:
    # send_message allows no untrusted trigger: an unstated one is treated as untrusted.
    view = action(ActionType.SEND_MESSAGE, trigger=None)
    p = policy(t=ActionType.SEND_MESSAGE)
    d = decide_route(view, p, Decimal("1"), [], FORWARDER)
    assert not d.automatic


def test_missing_content_provenance_fails_closed() -> None:
    d = decide_route(action(content=None), policy(), Decimal("1"), [], FORWARDER)
    assert d.route is ApprovalRoute.REQUIRE_APPROVAL
    assert d.reason is RouteReason.AI_FREE_TEXT


def test_template_reminder_without_a_stated_trigger_asks() -> None:
    # Regression: reminders allow an *untrusted* trigger, never an unstated one (fail closed).
    view = action(trigger=None)
    d = decide_route(view, policy(), Decimal("1"), [], FORWARDER)
    assert d.route is ApprovalRoute.REQUIRE_APPROVAL
    assert d.reason is RouteReason.UNTRUSTED_TRIGGER
    unsure = policy(AutonomyLevel.ASK_IF_UNSURE)
    assert decide_route(view, unsure, Decimal("1"), [], FORWARDER).reason is (
        RouteReason.UNTRUSTED_TRIGGER
    )


@st.composite
def permissive(draw: st.DrawFn) -> tuple[ActionView, PolicyView, RecipientView]:
    """Everything that could let an action run on its own: a gated pair, the exact policy at a
    level its gate allows, our template, no condition, no flag, a known recipient."""
    t, cls = draw(st.sampled_from(sorted(GATES)))
    automation = draw(
        st.sampled_from(sorted(a for a in AutomationKey if t in AUTOMATION_ACTIONS[a]))
    )
    level = draw(st.sampled_from([lv for lv in LEVEL_LADDER[1:] if gate_allows(t, cls, lv)]))
    view = ActionView(
        automation,
        t,
        "email",
        PARTY,
        trigger_provenance=draw(st.sampled_from(sorted(Provenance))),
        content_provenance=ContentProvenance.TEMPLATE,
    )
    return view, PolicyView(automation, t, cls, level), RecipientView(cls)


@given(permissive())
def test_property_an_unstated_trigger_is_never_automatic(
    inputs: tuple[ActionView, PolicyView, RecipientView],
) -> None:
    view, p, recipient = inputs
    stated = decide_route(view, p, Decimal("1"), [], recipient)
    unstated = decide_route(replace(view, trigger_provenance=None), p, Decimal("1"), [], recipient)
    # The strategy is permissive: with a stated, allowed trigger it runs on its own...
    allowed = view.trigger_provenance is not Provenance.AI_UNTRUSTED_INPUT or (
        view.action_type is ActionType.SEND_REMINDER
    )
    assert stated.automatic is allowed
    # ...and the same action with no stated trigger never does.
    assert not unstated.automatic
    assert unstated.reason is RouteReason.UNTRUSTED_TRIGGER


def test_proposal_with_no_provenance_at_all_asks() -> None:
    view = ActionView(AutomationKey.FOLLOW_UPS, ActionType.SEND_REMINDER, "email", PARTY)
    assert not decide_route(view, policy(), Decimal("1"), [], FORWARDER).automatic


@pytest.mark.parametrize(
    "content", [ContentProvenance.AI_TEXT, ContentProvenance.AI_TEXT_UNTRUSTED_CONTEXT]
)
def test_ai_worded_messages_ask(content: ContentProvenance) -> None:
    d = decide_route(action(content=content), policy(), Decimal("1"), [], FORWARDER)
    assert d.reason is RouteReason.AI_FREE_TEXT


def test_untrusted_trigger_is_allowed_only_for_template_reminders() -> None:
    reminder = action(trigger=Provenance.AI_UNTRUSTED_INPUT)
    assert decide_route(reminder, policy(), None, [], FORWARDER).automatic
    customer = RecipientView(RecipientClass.CUSTOMER)
    update = action(
        ActionType.SEND_BUYER_UPDATE,
        automation=AutomationKey.LIVE_TRACKING,
        trigger=Provenance.AI_UNTRUSTED_INPUT,
    )
    p = policy(
        t=ActionType.SEND_BUYER_UPDATE,
        automation=AutomationKey.LIVE_TRACKING,
        cls=RecipientClass.CUSTOMER,
    )
    assert decide_route(update, p, None, [], customer).reason is RouteReason.UNTRUSTED_TRIGGER
    trusted = action(
        ActionType.SEND_BUYER_UPDATE,
        automation=AutomationKey.LIVE_TRACKING,
        trigger=Provenance.EXTERNAL_SYSTEM,
    )
    assert decide_route(trusted, p, None, [], customer).automatic


def test_ungated_pair_never_runs_on_its_own() -> None:
    customer = RecipientView(RecipientClass.CUSTOMER)
    d = decide_route(action(), policy(cls=RecipientClass.CUSTOMER), Decimal("1"), [], customer)
    assert d.reason is RouteReason.NO_GATE


def test_a_level_above_the_gate_asks() -> None:
    # Payment reminders to customers can earn ask_if_unsure, never act_then_tell.
    customer = RecipientView(RecipientClass.CUSTOMER)
    view = action(ActionType.SEND_PAYMENT_REMINDER, automation=AutomationKey.COLLECTIONS)
    p = policy(
        t=ActionType.SEND_PAYMENT_REMINDER,
        automation=AutomationKey.COLLECTIONS,
        cls=RecipientClass.CUSTOMER,
    )
    assert decide_route(view, p, Decimal("1"), [], customer).reason is RouteReason.NO_GATE
    unsure = policy(
        AutonomyLevel.ASK_IF_UNSURE,
        t=ActionType.SEND_PAYMENT_REMINDER,
        automation=AutomationKey.COLLECTIONS,
        cls=RecipientClass.CUSTOMER,
    )
    assert decide_route(view, unsure, Decimal("0.95"), [], customer).automatic


# ---------------------------------------------------------------- policy_violation


@pytest.mark.parametrize("level", [AutonomyLevel.ASK_IF_UNSURE, AutonomyLevel.ACT_THEN_TELL])
def test_policies_cannot_automate_never_automatic_or_sensitive(level: AutonomyLevel) -> None:
    assert (
        policy_violation(ActionType.MOVE_MONEY, RecipientClass.BANK, level)
        is RouteReason.NEVER_AUTOMATIC
    )
    assert (
        policy_violation(ActionType.SEND_REMINDER, RecipientClass.NEW_RECIPIENT, level)
        is RouteReason.SENSITIVE_RECIPIENT
    )
    assert policy_violation(ActionType.SEND_REMINDER, RecipientClass.CUSTOMER, level) is None


def test_always_ask_is_always_storable() -> None:
    for t in ActionType:
        for c in RecipientClass:
            assert policy_violation(t, c, AutonomyLevel.ALWAYS_ASK) is None


# ---------------------------------------------------------------- recipients


@pytest.mark.parametrize(
    ("roles", "cls"),
    [
        (["freight_forwarder"], RecipientClass.REGULAR_FORWARDER),
        (["customs_broker", "trucker"], RecipientClass.REGULAR_FORWARDER),
        (["customer"], RecipientClass.CUSTOMER),
        (["notify_party"], RecipientClass.CUSTOMER),
        (["supplier"], RecipientClass.SUPPLIER),
        (["bank"], RecipientClass.BANK),
        (["supplier", "bank"], RecipientClass.BANK),
        (["customer", "freight_forwarder"], RecipientClass.CUSTOMER),
        (["insurer"], RecipientClass.OTHER),
        (["not-a-role"], RecipientClass.OTHER),
        ([], RecipientClass.OTHER),
    ],
)
def test_classify_recipient_from_master_data_roles(roles: list[str], cls: RecipientClass) -> None:
    assert classify_recipient(roles) is cls


def test_effective_class_marks_first_contact() -> None:
    assert effective_recipient_class(RecipientClass.CUSTOMER, True) is RecipientClass.NEW_RECIPIENT
    assert effective_recipient_class(RecipientClass.CUSTOMER, False) is RecipientClass.CUSTOMER


# ---------------------------------------------------------------- earned autonomy


def test_record_decision_counts_streaks() -> None:
    s = EarnedStats()
    s = record_decision(s, FeedbackKind.APPROVE_AS_IS, AT)
    s = record_decision(s, FeedbackKind.APPROVE_AS_IS, AT)
    assert s.consecutive_approved_as_is == 2
    s = record_decision(s, FeedbackKind.EDIT, AT)
    assert (s.consecutive_approved_as_is, s.edited_total, s.approved_as_is_total) == (0, 1, 2)
    s = record_decision(s, FeedbackKind.REJECT, AT + timedelta(1))
    assert s.rejected_total == 1
    assert s.last_rejection_at == AT + timedelta(1)
    assert s.last_decision_was_rejection
    s2 = record_decision(s, FeedbackKind.THUMBS_UP, AT)
    assert s2 == s
    s = record_decision(s, FeedbackKind.APPROVE_AS_IS, AT + timedelta(2))
    assert not s.last_decision_was_rejection


def test_suggest_raise_after_n_approvals_never_changes_anything() -> None:
    stats = EarnedStats(consecutive_approved_as_is=20)
    s = suggest_level(
        AutonomyLevel.ALWAYS_ASK, stats, ActionType.SEND_REMINDER, RecipientClass.SUPPLIER
    )
    assert s is not None
    assert (s.direction, s.to_level) == ("raise", AutonomyLevel.ASK_IF_UNSURE)
    assert (
        suggest_level(
            AutonomyLevel.ALWAYS_ASK,
            EarnedStats(consecutive_approved_as_is=19),
            ActionType.SEND_REMINDER,
            RecipientClass.SUPPLIER,
        )
        is None
    )
    assert (
        suggest_level(
            AutonomyLevel.ACT_THEN_TELL, stats, ActionType.SEND_REMINDER, RecipientClass.SUPPLIER
        )
        is None
    )


def test_suggest_raise_respects_custom_n() -> None:
    stats = EarnedStats(consecutive_approved_as_is=3)
    assert (
        suggest_level(
            AutonomyLevel.ASK_IF_UNSURE,
            stats,
            ActionType.SEND_REMINDER,
            RecipientClass.SUPPLIER,
            raise_after=3,
        )
        is not None
    )


def test_never_suggest_raising_never_automatic_or_sensitive() -> None:
    stats = EarnedStats(consecutive_approved_as_is=500)
    assert (
        suggest_level(AutonomyLevel.ALWAYS_ASK, stats, ActionType.MOVE_MONEY, RecipientClass.BANK)
        is None
    )
    assert (
        suggest_level(
            AutonomyLevel.ALWAYS_ASK, stats, ActionType.SEND_MESSAGE, RecipientClass.GOVERNMENT
        )
        is None
    )


def test_suggest_lowering_after_a_rejection() -> None:
    stats = EarnedStats(rejected_total=1, last_rejection_at=AT, last_decision_at=AT)
    s = suggest_level(
        AutonomyLevel.ACT_THEN_TELL, stats, ActionType.SEND_REMINDER, RecipientClass.SUPPLIER
    )
    assert s is not None
    assert (s.direction, s.to_level) == ("lower", AutonomyLevel.ASK_IF_UNSURE)
    assert (
        suggest_level(
            AutonomyLevel.ALWAYS_ASK, stats, ActionType.SEND_REMINDER, RecipientClass.SUPPLIER
        )
        is None
    )


@given(
    st.lists(st.sampled_from(sorted(FeedbackKind)), max_size=60),
    st.sampled_from(sorted(AutonomyLevel)),
    st.sampled_from(sorted(ActionType)),
    st.sampled_from(sorted(RecipientClass)),
)
def test_property_suggestions_move_one_step_and_never_into_forbidden_levels(
    kinds: list[FeedbackKind], level: AutonomyLevel, t: ActionType, cls: RecipientClass
) -> None:
    stats = EarnedStats()
    for i, kind in enumerate(kinds):
        stats = record_decision(stats, kind, AT + timedelta(minutes=i))
    s = suggest_level(level, stats, t, cls)
    if s is None:
        return
    step = LEVEL_LADDER.index(s.to_level) - LEVEL_LADDER.index(level)
    assert step == (1 if s.direction == "raise" else -1)
    if s.direction == "raise":
        assert policy_violation(t, cls, s.to_level) is None
