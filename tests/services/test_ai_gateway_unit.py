"""`AIGateway` pieces that need no database (ADR 0211): the actor, the version book, the
command registry, and that `apply_record_change` always goes to a person."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.approval_constants import (
    ACTIONS,
    AUTOMATION_ACTIONS,
    NEVER_AUTOMATIC,
    PERSON_ONLY,
    ActionType,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RouteReason,
    action_spec,
    may_propose,
)
from app.core.autonomy import ActionView, PolicyView, RecipientView, decide_route, policy_violation
from app.core.constants import ActorType
from app.core.desk_constants import DeskKey
from app.core.exceptions import BadRequestError
from app.core.tenancy import TenantContext
from app.services.ai_gateway import (
    SHIPMENT_COMMANDS,
    AIActor,
    AICommand,
    AICommandRegistry,
    CommandNotAllowedError,
    ShipmentArgs,
    StaleRecordError,
    VersionBook,
    commands,
    default_commands,
    risk_refresh,
    written_by_case,
)

CASE, TURN, TENANT = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def test_actor_labels_and_context() -> None:
    actor = AIActor(desk=DeskKey.DOCUMENTATION, case_id=CASE, turn_id=TURN)
    assert actor.label == "ai:documentation_desk"
    assert actor.request_id == f"ai:documentation_desk:{CASE}:{TURN}"
    assert len(actor.request_id) <= 128
    assert actor.dedupe_prefix == f"desk:{CASE}:"
    ctx = actor.context(TENANT)
    assert (ctx.tenant_id, ctx.actor_type, ctx.actor_id) == (TENANT, ActorType.AI, None)
    assert AIActor(job="intake").label == "ai:intake"
    assert AIActor().label == "ai:job"


def test_a_desks_own_writes_are_recognised() -> None:
    mine = AIActor(desk=DeskKey.LOGISTICS, case_id=CASE, turn_id=TURN).context(TENANT)
    assert written_by_case(mine, CASE)
    assert not written_by_case(mine, uuid.uuid4())
    person = TenantContext(
        tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=uuid.uuid4(), request_id=str(CASE)
    )
    assert not written_by_case(person, CASE)


def test_version_book_advances_and_refuses_unread_records() -> None:
    shipment = uuid.uuid4()
    book = VersionBook([("shipment", shipment, 3)])
    assert book.expected("shipment", shipment) == 3
    book.advance("shipment", shipment, 4)
    assert book.expected("shipment", shipment) == 4
    assert book.as_list() == [
        {"subject_type": "shipment", "subject_id": str(shipment), "version": 4}
    ]
    with pytest.raises(BadRequestError) as caught:
        book.expected("shipment", uuid.uuid4())
    assert caught.value.details == {"code": "version_unknown", "subject_type": "shipment"}


def test_only_four_shipment_commands_and_the_handoff_exist_for_ai() -> None:
    assert commands.names() == {
        "shipment.task_add",
        "shipment.task_update",
        "shipment.risk_refresh",
        "shipment.requirements_refresh",
        "desk.handoff",
        "tasks.add",
    }
    assert {c.name for c in SHIPMENT_COMMANDS} == commands.names() - {"desk.handoff", "tasks.add"}
    registry = default_commands()
    with pytest.raises(ValueError, match="already registered"):
        registry.register(AICommand("shipment.risk_refresh", ShipmentArgs, risk_refresh))
    assert AICommandRegistry().get("shipment.task_add") is None


def test_refusal_and_stale_errors_carry_stable_codes() -> None:
    refused = CommandNotAllowedError("shipment.transition", "not_allowed")
    assert refused.http_status == 403
    assert refused.details == {
        "code": "ai_command_not_allowed",
        "command": "shipment.transition",
        "reason": "not_allowed",
    }
    stale = StaleRecordError("shipment", CASE, 3)
    assert stale.http_status == 409
    assert stale.details is not None
    assert stale.details["code"] == "stale_record"


# ---------------------------------------------------------------- apply_record_change routing


def test_apply_record_change_is_an_internal_decision_but_not_never_automatic() -> None:
    spec = action_spec(ActionType.APPLY_RECORD_CHANGE)
    assert spec.applies_internally
    assert spec.is_decision
    assert not spec.sends_message
    assert ActionType.APPLY_RECORD_CHANGE not in NEVER_AUTOMATIC
    assert {ActionType.APPLY_RECORD_CHANGE} == PERSON_ONLY
    assert set(ACTIONS) == set(ActionType)
    assert may_propose(AutomationKey.LIVE_TRACKING, ActionType.APPLY_RECORD_CHANGE)
    assert ActionType.APPLY_RECORD_CHANGE in AUTOMATION_ACTIONS[AutomationKey.PURSER]
    assert not may_propose(AutomationKey.COLLECTIONS, ActionType.APPLY_RECORD_CHANGE)


@pytest.mark.parametrize("level", [AutonomyLevel.ASK_IF_UNSURE, AutonomyLevel.ACT_THEN_TELL])
def test_no_policy_can_make_a_record_change_automatic(level: AutonomyLevel) -> None:
    assert (
        policy_violation(ActionType.APPLY_RECORD_CHANGE, RecipientClass.OTHER, level)
        is RouteReason.NEVER_AUTOMATIC
    )
    assert (
        policy_violation(
            ActionType.APPLY_RECORD_CHANGE, RecipientClass.OTHER, AutonomyLevel.ALWAYS_ASK
        )
        is None
    )


@given(
    level=st.sampled_from(sorted(AutonomyLevel)),
    confidence=st.none() | st.decimals(min_value=0, max_value=1, places=4),
    automation=st.sampled_from([AutomationKey.LIVE_TRACKING, AutomationKey.PURSER]),
)
def test_property_a_record_change_always_asks_a_person(
    level: AutonomyLevel, confidence: Decimal | None, automation: AutomationKey
) -> None:
    action = ActionView(automation=automation, action_type=ActionType.APPLY_RECORD_CHANGE)
    policy = PolicyView(
        automation=automation,
        action_type=ActionType.APPLY_RECORD_CHANGE,
        recipient_class=RecipientClass.OTHER,
        level=level,
        confidence_threshold=Decimal("0"),
    )
    decision = decide_route(action, policy, confidence, [], RecipientView(RecipientClass.OTHER))
    assert not decision.automatic
    assert decision.reason is RouteReason.NEVER_AUTOMATIC
