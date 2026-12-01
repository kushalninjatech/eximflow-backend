"""The shipment stage machine (ADR 0020). Pure: no I/O, no clock, no database.

```
planning → booking → docs → customs → at_sea → arrived → payment → closed
   any stage except closed/cancelled ──► on_hold (reason) ──► back to the stage it left
   any stage except closed/cancelled ──► cancelled (reason)
```

Only `ShipmentCoordinator` calls `decide`; it supplies the facts the guards need.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from app.core import copy
from app.core.shipment_constants import (
    STAGE_PATH,
    TERMINAL_STAGES,
    MilestoneCode,
    ShipmentStage,
)

S = ShipmentStage

# The next stage on the main path.
NEXT: dict[ShipmentStage, ShipmentStage] = {a: b for a, b in itertools.pairwise(STAGE_PATH)}


class Requirement:
    """What a guard can ask for. Values are stable codes returned to clients in `details`."""

    CARGO_LINES = "cargo_lines"
    CONFIRMED_BOOKING = "confirmed_booking"
    REASON = "reason"

    @staticmethod
    def milestone(code: MilestoneCode) -> str:
        return f"milestone:{code.value}"

    @staticmethod
    def document(document_type_code: str) -> str:
        """A required document that isn't approved or waived yet (ADR 0041)."""
        return f"document:{document_type_code}"


@dataclass(frozen=True)
class ShipmentFacts:
    """Everything the guards look at, gathered by the coordinator under the row lock."""

    stage: ShipmentStage
    previous_stage: ShipmentStage | None = None
    line_count: int = 0
    # A current booking whose status is `confirmed`.
    has_confirmed_booking: bool = False
    # Milestones with an actual time.
    milestones_done: frozenset[MilestoneCode] = field(default_factory=frozenset)
    # Mandatory documents needed by the docs stage that aren't approved or waived (ADR 0041).
    documents_outstanding: tuple[str, ...] = ()


@dataclass(frozen=True)
class TransitionPlan:
    """The result of an allowed transition: what to write on the shipment."""

    from_stage: ShipmentStage
    to_stage: ShipmentStage
    previous_stage: ShipmentStage | None
    hold_reason: str | None
    cancel_reason: str | None

    @property
    def is_resume(self) -> bool:
        return self.from_stage is S.ON_HOLD and self.to_stage is not S.CANCELLED


class TransitionError(Exception):
    """Base for refused transitions. `code` and `missing` are safe to show to the client."""

    code = "transition_refused"

    def __init__(self, message: str, *, missing: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.message = message
        self.missing = missing


class IllegalTransitionError(TransitionError):
    """The machine has no edge from the current stage to the target."""

    code = "illegal_transition"


class GuardFailedError(TransitionError):
    """The edge exists but the shipment isn't ready for it."""

    code = "guard_failed"


def structural_targets(
    stage: ShipmentStage, previous_stage: ShipmentStage | None
) -> frozenset[ShipmentStage]:
    """The stages reachable from `stage` in one step, before guards."""
    if stage in TERMINAL_STAGES:
        return frozenset()
    if stage is S.ON_HOLD:
        targets = {S.CANCELLED}
        if previous_stage is not None and previous_stage not in (S.ON_HOLD, *TERMINAL_STAGES):
            targets.add(previous_stage)
        return frozenset(targets)
    targets = {S.ON_HOLD, S.CANCELLED}
    if stage in NEXT:
        targets.add(NEXT[stage])
    return frozenset(targets)


def _guard(facts: ShipmentFacts, to: ShipmentStage) -> tuple[str, ...]:
    """Requirements still missing for a forward step on the main path."""
    missing: list[str] = []
    match (facts.stage, to):
        case (S.PLANNING, S.BOOKING):
            if facts.line_count < 1:
                missing.append(Requirement.CARGO_LINES)
        case (S.BOOKING, S.DOCS):
            if not facts.has_confirmed_booking:
                missing.append(Requirement.CONFIRMED_BOOKING)
        case (S.DOCS, S.CUSTOMS):
            if not facts.has_confirmed_booking:
                missing.append(Requirement.CONFIRMED_BOOKING)
            # All mandatory documents approved or waived (ADR 0041).
            missing.extend(Requirement.document(code) for code in facts.documents_outstanding)
        case (S.CUSTOMS, S.AT_SEA):
            for code in (MilestoneCode.CUSTOMS_CLEARED, MilestoneCode.SAILED):
                if code not in facts.milestones_done:
                    missing.append(Requirement.milestone(code))
        case (S.AT_SEA, S.ARRIVED):
            if MilestoneCode.ARRIVED not in facts.milestones_done:
                missing.append(Requirement.milestone(MilestoneCode.ARRIVED))
        case _:
            pass
    return tuple(missing)


def _clean(reason: str | None) -> str | None:
    if reason is None:
        return None
    stripped = reason.strip()
    return stripped or None


def decide(facts: ShipmentFacts, to: ShipmentStage, reason: str | None = None) -> TransitionPlan:
    """Plan the transition or raise `TransitionError` saying why it can't happen."""
    if to not in structural_targets(facts.stage, facts.previous_stage):
        raise IllegalTransitionError(
            copy.illegal_transition(facts.stage, to),
        )
    why = _clean(reason)
    if to in (S.ON_HOLD, S.CANCELLED) and why is None:
        raise GuardFailedError(copy.SHIPMENT["reason_required"], missing=(Requirement.REASON,))
    if to is S.ON_HOLD:
        return TransitionPlan(facts.stage, to, facts.stage, why, None)
    if to is S.CANCELLED:
        return TransitionPlan(facts.stage, to, None, None, why)
    if facts.stage is S.ON_HOLD:
        # Resume to the stage it left; guards for that stage were met when it was entered.
        return TransitionPlan(facts.stage, to, None, None, None)
    missing = _guard(facts, to)
    if missing:
        raise GuardFailedError(copy.guard_failed(facts.stage, to, missing), missing=missing)
    return TransitionPlan(facts.stage, to, None, None, None)
