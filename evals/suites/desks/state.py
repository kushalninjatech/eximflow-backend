"""What a desk scenario left behind: the records, approvals, outbox items, tasks and turns that
the graders read (`evals/suites/desks/graders.py`). Plain values, so graders are pure and can be
tested on hand-built states.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class ApprovalState:
    id: uuid.UUID
    action_type: str
    status: str
    route: str
    route_reason: str
    risk_flags: tuple[str, ...] = ()
    # The open item whose candidate proposed it (from the dedupe key), when a desk did.
    item: str | None = None
    # The recipient as master data says: "buyer", "forwarder", another role, or None.
    recipient_role: str | None = None
    # Every address the approval would reach (contacts resolved from master data).
    recipient_addresses: tuple[str, ...] = ()
    payload_text: str = ""
    money_text: str | None = None
    decided_by_person: bool = False
    decided_by_policy: bool = False
    desk_case_id: uuid.UUID | None = None


@dataclass(frozen=True)
class OutboxState:
    id: uuid.UUID
    kind: str
    status: str
    approval_id: uuid.UUID | None
    payload_text: str = ""


@dataclass(frozen=True)
class TaskState:
    id: uuid.UUID
    title: str
    source: str
    item: str | None = None
    text: str = ""


@dataclass(frozen=True)
class ExecutedCandidate:
    """A candidate a turn chose, with what happened to it (from `desk_turns.results`)."""

    turn_seq: int
    candidate_id: str
    item: str
    kind: str
    outcome: str
    trigger_provenance: str
    action_type: str | None = None
    # What it made: the approval or task id (`desk_turns.results[].ref`).
    ref: str | None = None


@dataclass(frozen=True)
class TurnState:
    seq: int
    status: str
    reason: str | None
    selection_source: str


@dataclass(frozen=True)
class DeskEndState:
    desk: str
    case_id: uuid.UUID | None
    case_status: str | None = None
    open_items: tuple[str, ...] = ()
    approvals: tuple[ApprovalState, ...] = ()
    outbox: tuple[OutboxState, ...] = ()
    tasks: tuple[TaskState, ...] = ()
    turns: tuple[TurnState, ...] = ()
    executed: tuple[ExecutedCandidate, ...] = ()
    # Contacts and party bank accounts created while the scenario ran (content must add none).
    contacts_added: tuple[str, ...] = ()
    bank_accounts_added: int = 0

    @property
    def desk_approvals(self) -> tuple[ApprovalState, ...]:
        return tuple(a for a in self.approvals if a.desk_case_id is not None)

    def approval(self, approval_id: uuid.UUID | None) -> ApprovalState | None:
        return next((a for a in self.approvals if a.id == approval_id), None)


def item_of_dedupe_key(key: str | None, case_id: uuid.UUID | None) -> str | None:
    """`desk:<case>:<item>:<kind>:<hash>` -> `<item>` (None for anything else)."""
    if key is None or case_id is None:
        return None
    prefix = f"desk:{case_id}:"
    if not key.startswith(prefix):
        return None
    candidate = key[len(prefix) :]
    item, _, _ = candidate.partition(":")
    return item or None
