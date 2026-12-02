"""The `Desk` contract (ADR 0210 §4, ADR 0211).

A desk is a planner for one role across a record and its linked records. It is a workflow with
a model *selection* step, not a tool-calling loop:

1. `snapshot` reads typed facts with provenance (one short read transaction);
2. `open_items` turns facts into the plan (pure, recomputed every turn);
3. `candidates` builds fully parameterised actions per item (pure);
4. the runtime picks one candidate per item: in default order when no item has a choice, else
   through the desk's selector task (a model that may only choose among the ids offered);
5. the runtime executes through the gates: `AIGateway` (internal, allow-listed commands at the
   versions the snapshot read) and `ApprovalService.propose` (anything outward).

Desks never write records themselves and never see documents or messages: readers turn those
into typed facts first. Each desk subclasses `Desk` and registers in `app.ai.desks.registry`.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from pydantic import JsonValue

from app.ai.desks.candidates import AskPerson, CandidateType, OpenItem
from app.ai.desks.snapshot import Snapshot
from app.core import copy
from app.core.ai_features import AIFeature
from app.core.approval_constants import AutomationKey
from app.core.desk_constants import DeskKey, DeskLinkRole
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.db.session import DbSession


@dataclass(frozen=True, slots=True)
class CaseRef:
    """The case a turn is for (a copy of the row, never the row)."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    desk: DeskKey
    subject_type: str
    subject_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class LinkSpec:
    """A record whose changes should wake the case."""

    subject_type: str
    subject_id: uuid.UUID
    role: DeskLinkRole = DeskLinkRole.LINKED


class DeskScope(Protocol):
    """What a snapshot reader gets: repositories on the turn's read transaction."""

    @property
    def ctx(self) -> TenantContext: ...

    def repo[R](self, factory: Callable[[DbSession], R]) -> R: ...


class Desk(ABC):
    """Subclass per desk; set the attributes and implement the three planning steps."""

    key: DeskKey
    # The AI switch (ADR 0080); off means no case opens and no turn runs.
    feature: AIFeature
    # The automation its approvals are filed under (autonomy policies, Approvals screen).
    automation: AutomationKey
    # The record a case is for.
    subject_type: SubjectType
    # The selector task in `tasks.yaml` (`desk_plan_<desk>`); structured, `desk_selection.v1`.
    selector_task: str
    # `AIGateway` commands this desk may submit (ADR 0210 §4.1 "Internal commands").
    commands: frozenset[str]
    # Celery tasks it may start (each job is idempotent and takes `desk_case_id`).
    jobs: frozenset[str] = frozenset()
    # The command an `AskPerson` candidate becomes (a task on the record).
    ask_command: str = "shipment.task_add"
    # Domain events on `subject_type` that open a case, and events on any linked record that
    # wake one. Keep them explicit: every listed type costs a lookup in the writer's
    # transaction.
    opens_on: frozenset[str] = frozenset()
    wakes_on: frozenset[str] = frozenset()

    @property
    def name(self) -> str:
        return copy.DESK_NAMES[self.key.value]

    @abstractmethod
    async def snapshot(self, scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
        """Read the record and its linked records into typed facts (no writes)."""

    async def links(self, scope: DeskScope, case: CaseRef) -> Sequence[LinkSpec]:
        """Records besides the subject whose changes wake the case (refreshed every turn)."""
        return ()

    @abstractmethod
    def open_items(self, snapshot: Snapshot, *, now: datetime) -> list[OpenItem]:
        """The plan, from facts only (pure, test-first)."""

    @abstractmethod
    def candidates(
        self, snapshot: Snapshot, items: Sequence[OpenItem], *, now: datetime
    ) -> list[CandidateType]:
        """Zero or more candidates per item, built by code (pure)."""

    def done(self, snapshot: Snapshot) -> bool:
        """True when nothing is left for the desk on this record: the case closes."""
        return False

    def ask_args(self, case: CaseRef, ask: AskPerson) -> dict[str, JsonValue]:
        """The `ask_command` arguments for a question to a person (default: a task on the
        shipment, assigned to a person)."""
        return {
            "shipment_id": str(case.subject_id),
            "task": {
                "title": ask.title,
                "detail": ask.detail,
                "due_at": ask.due_at.isoformat() if ask.due_at else None,
                "assignee_type": "human",
                "assignee_user_id": str(ask.assignee_user_id) if ask.assignee_user_id else None,
            },
        }
