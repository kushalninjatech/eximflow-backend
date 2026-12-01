"""Open items and the candidate actions code builds for them (ADR 0210 §4.2 steps 2-3).

An open item is one line of the plan ("BL draft not received; docs cut-off in 30 h"). It is
recomputed from facts every turn, so no model can edit it, and the same list is the "Next steps"
a person works from with AI off.

A candidate is a fully parameterised action for one item: a job to start, an internal command,
an approval to propose, a question for a person, or a wait. Recipients come from master data,
amounts from records and wording from templates. Its id is derived from the item, the kind and
the parameters, so the same action has the same id turn after turn (and re-running it is a
no-op through its dedupe key), and a model choosing among ids can't invent an action.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
)

from app.ai.desks.snapshot import canonical_json
from app.core.approval_constants import ActionType
from app.core.constants import Channel, TaskQueueName
from app.core.desk_constants import MAX_CANDIDATES, MAX_ITEMS, CandidateKind, Provenance
from app.schemas.approval import MoneyIn, Reasoning

ItemKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.:\-]{0,79}$")]
CandidateId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_.:\-]{1,120}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Code = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$")]
CommandName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]*\.[a-z][a-z_]*$")]
TaskName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]{2,119}$")]


class OpenItem(BaseModel):
    """One line of the plan, built by the desk's rules (pure)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: ItemKey
    # Our own wording (app/core/copy.py), never text from outside the company.
    title: Label
    deadline: AwareDatetime | None = None
    depends_on: tuple[ItemKey, ...] = ()
    # Lower comes first.
    priority: Annotated[int, Field(ge=0, le=10_000)] = 100
    # The facts that raised it, and the least trusted provenance among them.
    facts: tuple[str, ...] = ()
    provenance: Provenance = Provenance.DETERMINISTIC
    # Who the item waits on, as a code ("forwarder", "buyer", "bank", "person").
    waiting_on: Code | None = None


class ProposalDraft(BaseModel):
    """An approval as a desk builds it; the runtime adds the automation, the dedupe key, the
    case and turn ids and the selector's run (`app.schemas.approval.ProposalCreate`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    action_type: ActionType
    summary: Label
    subject_type: Annotated[str, StringConstraints(max_length=64)] | None = None
    subject_id: uuid.UUID | None = None
    channel: Channel | None = None
    recipient_party_id: uuid.UUID | None = None
    recipient_contact_ids: tuple[uuid.UUID, ...] = ()
    target_system: Annotated[str, StringConstraints(max_length=64)] | None = None
    payload: dict[str, JsonValue]
    reasoning: Reasoning
    confidence: Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)] | None = None
    risk_flags: tuple[Code, ...] = ()
    money: MoneyIn | None = None
    expires_at: AwareDatetime | None = None


class _Candidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: CandidateId
    item_key: ItemKey
    # Our own wording: what this candidate does ("Ask the forwarder for the BL draft").
    label: Label
    priority: Annotated[int, Field(ge=0, le=10_000)] = 100
    # The least trusted provenance of the facts that triggered it (ADR 0210 §5.2).
    trigger_provenance: Provenance = Provenance.DETERMINISTIC


class StartJob(_Candidate):
    """Enqueue an allow-listed job with the case as correlation id (the job is idempotent)."""

    kind: Literal["start_job"] = "start_job"
    job: TaskName
    payload: dict[str, JsonValue] = Field(default_factory=dict)
    queue: TaskQueueName = TaskQueueName.AI_FAST


class SubmitCommand(_Candidate):
    """An internal write through `AIGateway` (allow-listed command, expected versions)."""

    kind: Literal["submit_command"] = "submit_command"
    command: CommandName
    args: dict[str, JsonValue] = Field(default_factory=dict)


class ProposeApproval(_Candidate):
    """Anything outward, any commitment and any other record change: `ApprovalService.propose`."""

    kind: Literal["propose_approval"] = "propose_approval"
    proposal: ProposalDraft


class AskPerson(_Candidate):
    """A task for a person on the record (the desk's `ask_command`)."""

    kind: Literal["ask_person"] = "ask_person"
    title: Label
    detail: Annotated[str, StringConstraints(max_length=2000)] | None = None
    due_at: AwareDatetime | None = None
    assignee_user_id: uuid.UUID | None = None


class Wait(_Candidate):
    """Do nothing now; look again at `until` (or at the next change)."""

    kind: Literal["wait"] = "wait"
    until: AwareDatetime | None = None
    reason: Code


Candidate = Annotated[
    StartJob | SubmitCommand | ProposeApproval | AskPerson | Wait,
    Field(discriminator="kind"),
]
CandidateType = StartJob | SubmitCommand | ProposeApproval | AskPerson | Wait


def candidate_id(item_key: str, kind: CandidateKind, params: Mapping[str, Any]) -> str:
    """`<item>:<kind>:<12 hex of the parameters>`: stable across turns for the same action."""
    digest = hashlib.sha256(canonical_json(dict(params)).encode()).hexdigest()[:12]
    return f"{item_key}:{kind.value}:{digest}"


def start_job(
    item: OpenItem,
    *,
    job: str,
    label: str,
    payload: Mapping[str, JsonValue] | None = None,
    queue: TaskQueueName = TaskQueueName.AI_FAST,
    priority: int = 100,
) -> StartJob:
    params = {"job": job, "payload": dict(payload or {}), "queue": queue.value}
    return StartJob(
        id=candidate_id(item.key, CandidateKind.START_JOB, params),
        item_key=item.key,
        label=label,
        priority=priority,
        trigger_provenance=item.provenance,
        job=job,
        payload=dict(payload or {}),
        queue=queue,
    )


def submit_command(
    item: OpenItem,
    *,
    command: str,
    args: Mapping[str, JsonValue],
    label: str,
    priority: int = 100,
) -> SubmitCommand:
    params = {"command": command, "args": dict(args)}
    return SubmitCommand(
        id=candidate_id(item.key, CandidateKind.SUBMIT_COMMAND, params),
        item_key=item.key,
        label=label,
        priority=priority,
        trigger_provenance=item.provenance,
        command=command,
        args=dict(args),
    )


def propose(
    item: OpenItem, *, draft: ProposalDraft, label: str, priority: int = 100
) -> ProposeApproval:
    params = draft.model_dump(mode="json")
    return ProposeApproval(
        id=candidate_id(item.key, CandidateKind.PROPOSE_APPROVAL, params),
        item_key=item.key,
        label=label,
        priority=priority,
        trigger_provenance=item.provenance,
        proposal=draft,
    )


def ask_person(
    item: OpenItem,
    *,
    title: str,
    label: str,
    detail: str | None = None,
    due_at: AwareDatetime | None = None,
    assignee_user_id: uuid.UUID | None = None,
    priority: int = 100,
) -> AskPerson:
    params = {
        "title": title,
        "detail": detail,
        "due_at": due_at.isoformat() if due_at else None,
        "assignee_user_id": str(assignee_user_id) if assignee_user_id else None,
    }
    return AskPerson(
        id=candidate_id(item.key, CandidateKind.ASK_PERSON, params),
        item_key=item.key,
        label=label,
        priority=priority,
        trigger_provenance=item.provenance,
        title=title,
        detail=detail,
        due_at=due_at,
        assignee_user_id=assignee_user_id,
    )


def wait(
    item: OpenItem,
    *,
    reason: str,
    label: str,
    until: AwareDatetime | None = None,
    priority: int = 100,
) -> Wait:
    params = {"reason": reason, "until": until.isoformat() if until else None}
    return Wait(
        id=candidate_id(item.key, CandidateKind.WAIT, params),
        item_key=item.key,
        label=label,
        priority=priority,
        trigger_provenance=item.provenance,
        until=until,
        reason=reason,
    )


class PlanError(ValueError):
    """A desk built an inconsistent plan (a bug in its rules, never a model's doing)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def check_plan(items: Sequence[OpenItem], candidates: Sequence[CandidateType]) -> None:
    """Item keys and candidate ids are unique, every candidate belongs to an item, and the
    plan fits the selector's limits."""
    if len(items) > MAX_ITEMS:
        raise PlanError("too_many_items", f"at most {MAX_ITEMS} open items per turn")
    if len(candidates) > MAX_CANDIDATES:
        raise PlanError("too_many_candidates", f"at most {MAX_CANDIDATES} candidates per turn")
    keys = [i.key for i in items]
    if len(set(keys)) != len(keys):
        raise PlanError("duplicate_item", "open item keys must be unique")
    ids = [c.id for c in candidates]
    if len(set(ids)) != len(ids):
        raise PlanError("duplicate_candidate", "candidate ids must be unique")
    known = set(keys)
    for c in candidates:
        if c.item_key not in known:
            raise PlanError("orphan_candidate", f"candidate {c.id} has no open item")


def recorded(candidate: CandidateType) -> dict[str, JsonValue]:
    """A candidate as stored on its turn: everything a person needs to see what it would do."""
    data: dict[str, JsonValue] = candidate.model_dump(mode="json")
    return data
