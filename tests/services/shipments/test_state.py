"""The shipment stage machine: every (from, to) pair, every guard, hold/resume, cancel."""

from __future__ import annotations

import itertools

import pytest

from app.core.shipment_constants import STAGE_PATH, MilestoneCode, ShipmentStage
from app.services.shipments import state
from app.services.shipments.state import (
    GuardFailedError,
    IllegalTransitionError,
    Requirement,
    ShipmentFacts,
    decide,
    structural_targets,
)

S = ShipmentStage
ALL_DONE = frozenset(MilestoneCode)

# The complete edge list of the machine (ADR 0020). Anything not here is illegal.
FORWARD = {
    (S.PLANNING, S.BOOKING),
    (S.BOOKING, S.DOCS),
    (S.DOCS, S.CUSTOMS),
    (S.CUSTOMS, S.AT_SEA),
    (S.AT_SEA, S.ARRIVED),
    (S.ARRIVED, S.PAYMENT),
    (S.PAYMENT, S.CLOSED),
}
ACTIVE = [s for s in S if s not in (S.CLOSED, S.CANCELLED, S.ON_HOLD)]
HOLD = {(s, S.ON_HOLD) for s in ACTIVE}
CANCEL = {(s, S.CANCELLED) for s in [*ACTIVE, S.ON_HOLD]}
ALLOWED_NOT_ON_HOLD = FORWARD | HOLD | CANCEL


def ready(stage: ShipmentStage, previous: ShipmentStage | None = None) -> ShipmentFacts:
    """Facts that satisfy every guard."""
    return ShipmentFacts(
        stage=stage,
        previous_stage=previous,
        line_count=3,
        has_confirmed_booking=True,
        milestones_done=ALL_DONE,
    )


def test_main_path_is_the_documented_order() -> None:
    assert STAGE_PATH == (
        S.PLANNING,
        S.BOOKING,
        S.DOCS,
        S.CUSTOMS,
        S.AT_SEA,
        S.ARRIVED,
        S.PAYMENT,
        S.CLOSED,
    )
    assert set(state.NEXT.items()) == FORWARD


@pytest.mark.parametrize(
    ("frm", "to"),
    [(a, b) for a, b in itertools.product(S, S) if a is not S.ON_HOLD],
    ids=lambda s: s.value,
)
def test_every_pair_outside_hold(frm: ShipmentStage, to: ShipmentStage) -> None:
    facts = ready(frm)
    if (frm, to) in ALLOWED_NOT_ON_HOLD:
        plan = decide(facts, to, "a reason")
        assert plan.from_stage is frm
        assert plan.to_stage is to
    else:
        with pytest.raises(IllegalTransitionError) as exc:
            decide(facts, to, "a reason")
        assert exc.value.code == "illegal_transition"


@pytest.mark.parametrize("previous", ACTIVE, ids=lambda s: s.value)
@pytest.mark.parametrize("to", list(S), ids=lambda s: s.value)
def test_every_pair_from_hold(previous: ShipmentStage, to: ShipmentStage) -> None:
    facts = ready(S.ON_HOLD, previous)
    if to in (previous, S.CANCELLED):
        plan = decide(facts, to, "a reason")
        assert plan.to_stage is to
    else:
        with pytest.raises(IllegalTransitionError):
            decide(facts, to, "a reason")


@pytest.mark.parametrize("stage", list(S), ids=lambda s: s.value)
def test_structural_targets_match_the_edge_list(stage: ShipmentStage) -> None:
    expected = {b for a, b in ALLOWED_NOT_ON_HOLD if a is stage}
    if stage is S.ON_HOLD:
        assert structural_targets(stage, S.DOCS) == {S.DOCS, S.CANCELLED}
    else:
        assert structural_targets(stage, None) == expected


@pytest.mark.parametrize("terminal", [S.CLOSED, S.CANCELLED])
def test_terminal_stages_go_nowhere(terminal: ShipmentStage) -> None:
    assert structural_targets(terminal, None) == frozenset()
    for to in S:
        with pytest.raises(IllegalTransitionError):
            decide(ready(terminal), to, "reason")


def test_hold_without_a_known_previous_stage_can_only_be_cancelled() -> None:
    assert structural_targets(S.ON_HOLD, None) == {S.CANCELLED}
    assert structural_targets(S.ON_HOLD, S.ON_HOLD) == {S.CANCELLED}
    assert structural_targets(S.ON_HOLD, S.CLOSED) == {S.CANCELLED}


# ---------------------------------------------------------------- guards


def test_planning_to_booking_needs_a_line() -> None:
    facts = ShipmentFacts(stage=S.PLANNING)
    with pytest.raises(GuardFailedError) as exc:
        decide(facts, S.BOOKING)
    assert exc.value.missing == (Requirement.CARGO_LINES,)
    assert exc.value.code == "guard_failed"
    assert decide(ShipmentFacts(stage=S.PLANNING, line_count=1), S.BOOKING).to_stage is S.BOOKING


@pytest.mark.parametrize(("frm", "to"), [(S.BOOKING, S.DOCS), (S.DOCS, S.CUSTOMS)])
def test_docs_and_customs_need_a_confirmed_booking(frm: ShipmentStage, to: ShipmentStage) -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(ShipmentFacts(stage=frm, line_count=1), to)
    assert exc.value.missing == (Requirement.CONFIRMED_BOOKING,)
    plan = decide(ShipmentFacts(stage=frm, line_count=1, has_confirmed_booking=True), to)
    assert plan.to_stage is to


@pytest.mark.parametrize(
    ("done", "missing"),
    [
        (frozenset(), ("milestone:CUSTOMS_CLEARED", "milestone:SAILED")),
        (frozenset({MilestoneCode.SAILED}), ("milestone:CUSTOMS_CLEARED",)),
        (frozenset({MilestoneCode.CUSTOMS_CLEARED}), ("milestone:SAILED",)),
    ],
)
def test_customs_to_at_sea_needs_clearance_and_sailing(
    done: frozenset[MilestoneCode], missing: tuple[str, ...]
) -> None:
    facts = ShipmentFacts(stage=S.CUSTOMS, has_confirmed_booking=True, milestones_done=done)
    with pytest.raises(GuardFailedError) as exc:
        decide(facts, S.AT_SEA)
    assert exc.value.missing == missing


def test_customs_to_at_sea_with_both_milestones() -> None:
    facts = ShipmentFacts(
        stage=S.CUSTOMS,
        milestones_done=frozenset({MilestoneCode.SAILED, MilestoneCode.CUSTOMS_CLEARED}),
    )
    assert decide(facts, S.AT_SEA).to_stage is S.AT_SEA


def test_arrived_needs_an_arrival_milestone() -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(ShipmentFacts(stage=S.AT_SEA), S.ARRIVED)
    assert exc.value.missing == ("milestone:ARRIVED",)
    facts = ShipmentFacts(stage=S.AT_SEA, milestones_done=frozenset({MilestoneCode.ARRIVED}))
    assert decide(facts, S.ARRIVED).to_stage is S.ARRIVED


def test_payment_and_closed_have_no_extra_guards() -> None:
    assert decide(ShipmentFacts(stage=S.ARRIVED), S.PAYMENT).to_stage is S.PAYMENT
    assert decide(ShipmentFacts(stage=S.PAYMENT), S.CLOSED).to_stage is S.CLOSED


def test_closed_needs_the_payment_stage() -> None:
    for stage in [s for s in ACTIVE if s is not S.PAYMENT]:
        with pytest.raises(IllegalTransitionError):
            decide(ready(stage), S.CLOSED)


# ---------------------------------------------------------------- hold, resume, cancel


@pytest.mark.parametrize("to", [S.ON_HOLD, S.CANCELLED])
@pytest.mark.parametrize("reason", [None, "", "   "])
def test_hold_and_cancel_need_a_reason(to: ShipmentStage, reason: str | None) -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(ready(S.DOCS), to, reason)
    assert exc.value.missing == (Requirement.REASON,)


def test_hold_records_where_it_came_from_and_why() -> None:
    plan = decide(ready(S.CUSTOMS), S.ON_HOLD, "  Waiting for the LC amendment ")
    assert plan.previous_stage is S.CUSTOMS
    assert plan.hold_reason == "Waiting for the LC amendment"
    assert plan.cancel_reason is None
    assert not plan.is_resume


def test_resume_clears_hold_and_skips_guards() -> None:
    # The guards were met when the shipment entered the stage; resuming doesn't re-check them.
    facts = ShipmentFacts(stage=S.ON_HOLD, previous_stage=S.AT_SEA)
    plan = decide(facts, S.AT_SEA)
    assert plan.is_resume
    assert plan.previous_stage is None
    assert plan.hold_reason is None


def test_cancel_records_reason_and_is_not_a_resume() -> None:
    plan = decide(ShipmentFacts(stage=S.ON_HOLD, previous_stage=S.DOCS), S.CANCELLED, "Lost")
    assert plan.cancel_reason == "Lost"
    assert plan.previous_stage is None
    assert not plan.is_resume


def test_forward_transitions_ignore_the_reason() -> None:
    plan = decide(ready(S.ARRIVED), S.PAYMENT, "ignored")
    assert plan.hold_reason is None
    assert plan.cancel_reason is None


def test_messages_are_readable_and_never_say_agent() -> None:
    with pytest.raises(IllegalTransitionError) as illegal:
        decide(ready(S.PLANNING), S.CLOSED)
    assert illegal.value.message == "A shipment can't move from Planning to Closed."
    with pytest.raises(GuardFailedError) as guard:
        decide(ShipmentFacts(stage=S.CUSTOMS), S.AT_SEA)
    assert guard.value.message == (
        'To move to At sea this shipment needs the milestone "Cleared by customs",'
        ' the milestone "Sailed".'
    )
    assert "agent" not in (illegal.value.message + guard.value.message).lower()
