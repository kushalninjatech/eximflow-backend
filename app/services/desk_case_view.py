"""How a desk case's plan steps and turns read on the case screen (AI-03, AI-11; ADR 0451).

Pure: every function takes rows the caller already fetched (one batched query per page) and
`now`. Nothing here is stored; a step's state is a read model derived from the approvals and
tasks the desk created for it, the case's newest completed turn and the plan itself.

An approval or task belongs to a step only through its dedupe key, which the runtime builds as
`desk:<case_id>:<candidate_id>` with `candidate_id = <item_key>:<kind>:<12 hex>`
(`AIActor.dedupe_prefix`, `candidates.candidate_id`).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from app.core import copy
from app.core.approval_constants import APPROVED_STATUSES, ApprovalRoute, ApprovalStatus
from app.core.desk_constants import (
    CandidateKind,
    CandidateOutcome,
    OpenItemState,
    SelectionReason,
)
from app.core.shipment_constants import OPEN_TASK_STATUSES
from app.models.approval import Approval
from app.models.desk import DeskTurn
from app.models.task import Task
from app.schemas.desk import (
    DeskNextActionRead,
    DeskPlanItemRead,
    OpenItemRead,
    TurnSelectionRead,
)

_HEX12 = re.compile(r"^[0-9a-f]{12}$")
_KINDS = {k.value for k in CandidateKind}
_BLOCKING_APPROVALS = {ApprovalStatus.REJECTED.value, ApprovalStatus.EXPIRED.value}
_BLOCKING_OUTCOMES = {CandidateOutcome.FAILED.value, CandidateOutcome.REFUSED.value}
_MOVING_OUTCOMES = {CandidateOutcome.ENQUEUED.value, CandidateOutcome.DONE.value}


def desk_prefix(case_id: uuid.UUID) -> str:
    """Dedupe keys of what a case's turns create start with this."""
    return f"desk:{case_id}:"


def parse_desk_dedupe(
    dedupe_key: str | None, case_id: uuid.UUID
) -> tuple[str, CandidateKind] | None:
    """The item key and candidate kind of a dedupe key written by this case, or None.

    Item keys may contain `:`, so the candidate id is split from the right. A key of another
    case, or one that isn't `<item>:<kind>:<12 hex>`, doesn't parse."""
    prefix = desk_prefix(case_id)
    if not dedupe_key or not dedupe_key.startswith(prefix):
        return None
    parts = dedupe_key[len(prefix) :].rsplit(":", 2)
    if len(parts) != 3:
        return None
    item_key, kind, digest = parts
    if not item_key or kind not in _KINDS or not _HEX12.match(digest):
        return None
    return item_key, CandidateKind(kind)


def newest_by_item[Row: (Approval, Task)](
    rows: Iterable[Row], case_id: uuid.UUID
) -> dict[str, Row]:
    """Each item's newest row by `(created_at, id)`, among rows this case's turns created."""
    out: dict[str, Row] = {}
    for row in rows:
        parsed = parse_desk_dedupe(row.dedupe_key, case_id)
        if parsed is None:
            continue
        key = parsed[0]
        held = out.get(key)
        if held is None or (row.created_at, row.id) > (held.created_at, held.id):
            out[key] = row
    return out


def _when(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _candidates(turn: DeskTurn | None) -> dict[str, dict[str, Any]]:
    if turn is None:
        return {}
    return {str(c["id"]): c for c in turn.candidates if "id" in c}


def _selected_for(turn: DeskTurn | None, key: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """S: the selected entry of `turn` whose candidate is for item `key`, with that candidate."""
    if turn is None or not turn.selection:
        return None
    candidates = _candidates(turn)
    for entry in _entries(turn.selection.get("selected", [])):
        candidate = candidates.get(str(entry.get("candidate_id")))
        if candidate is not None and candidate.get("item_key") == key:
            return entry, candidate
    return None


def _result_for(turn: DeskTurn | None, key: str) -> dict[str, Any] | None:
    """R: the result of `turn` for item `key`."""
    if turn is None:
        return None
    return next((r for r in turn.results if r.get("item_key") == key), None)


def item_state(
    item: OpenItemRead,
    *,
    open_keys: Iterable[str],
    approval: Approval | None,
    task: Task | None,
    turn: DeskTurn | None,
    now: datetime,
) -> tuple[OpenItemState, datetime | None]:
    """The state of an open plan step and, when `scheduled`, when. The first rule that matches
    wins (ADR 0451): waiting for you, blocked, scheduled, in progress, open."""
    selected = _selected_for(turn, item.key)
    result = _result_for(turn, item.key)
    outcome = result.get("outcome") if result else None
    # 1. A person has to act.
    if (
        approval is not None
        and approval.status == ApprovalStatus.PENDING.value
        and approval.route == ApprovalRoute.REQUIRE_APPROVAL.value
    ) or (task is not None and task.status in OPEN_TASK_STATUSES):
        return OpenItemState.WAITING_FOR_YOU, None
    # 2. Something stands in the way.
    keys = set(open_keys)
    if (
        any(d in keys for d in item.depends_on)
        or (approval is not None and approval.status in _BLOCKING_APPROVALS)
        or outcome in _BLOCKING_OUTCOMES
    ):
        return OpenItemState.BLOCKED, None
    # 3. The desk looks again later.
    if selected is not None:
        entry, candidate = selected
        defer_until = _when(entry.get("defer_until"))
        if defer_until is not None and defer_until > now:
            return OpenItemState.SCHEDULED, defer_until
        if (
            outcome == CandidateOutcome.WAITING.value
            and candidate.get("kind") == CandidateKind.WAIT.value
        ):
            until = _when(candidate.get("until"))
            if until is not None and until > now:
                return OpenItemState.SCHEDULED, until
    # 4. Under way.
    if (
        (approval is not None and approval.status in APPROVED_STATUSES)
        or (
            approval is not None
            and approval.status == ApprovalStatus.PENDING.value
            and approval.route == ApprovalRoute.AUTO_WITH_UNDO.value
        )
        or outcome in _MOVING_OUTCOMES
        or item.waiting_on is not None
    ):
        return OpenItemState.IN_PROGRESS, None
    return OpenItemState.OPEN, None


def next_action(key: str, turn: DeskTurn | None) -> DeskNextActionRead | None:
    """The candidate `turn` chose for the item; otherwise its first by `(priority, id)`."""
    selected = _selected_for(turn, key)
    if selected is not None:
        candidate: dict[str, Any] | None = selected[1]
    else:
        mine = [c for c in _candidates(turn).values() if c.get("item_key") == key]
        mine.sort(key=lambda c: (int(c.get("priority", 100)), str(c["id"])))
        candidate = mine[0] if mine else None
    if candidate is None:
        return None
    return DeskNextActionRead(
        candidate_id=str(candidate["id"]),
        kind=CandidateKind(candidate["kind"]),
        label=str(candidate["label"]),
    )


def plan_item_read(
    item: OpenItemRead,
    *,
    approval: Approval | None,
    task: Task | None,
    names: Mapping[uuid.UUID, str],
    turn: DeskTurn | None = None,
    open_keys: Iterable[str] = (),
    now: datetime | None = None,
    done_at: datetime | None = None,
) -> DeskPlanItemRead:
    """A plan step as the case returns it. With `done_at` it is a finished step (`done`, no
    next action); otherwise its state is derived from `turn` (the newest completed one)."""
    if done_at is not None:
        state, scheduled_for, action = OpenItemState.DONE, None, None
    else:
        assert now is not None, "an open step's state needs `now`"
        state, scheduled_for = item_state(
            item, open_keys=open_keys, approval=approval, task=task, turn=turn, now=now
        )
        action = next_action(item.key, turn)
    decided_by = approval.decided_by if approval is not None else None
    return DeskPlanItemRead(
        **item.model_dump(),
        state=state,
        state_label=copy.DESK_ITEM_STATE_LABELS[state.value],
        approval_id=approval.id if approval is not None else None,
        task_id=task.id if task is not None else None,
        scheduled_for=scheduled_for,
        done_at=done_at,
        next_action=action,
        proposed_by_desk=approval is not None or task is not None,
        decided_by_name=names.get(decided_by) if decided_by is not None else None,
    )


def done_at_of(raw: Mapping[str, Any]) -> datetime | None:
    """When a stored finished step was done."""
    return _when(raw.get("done_at"))


def turn_selections(turn: DeskTurn) -> list[TurnSelectionRead]:
    """What the turn chose, in stored order, each with its result. Ids that aren't among the
    turn's candidates (a `needs_review` answer) are skipped."""
    if not turn.selection:
        return []
    candidates = _candidates(turn)
    results = {str(r["candidate_id"]): r for r in turn.results if r.get("candidate_id")}
    out: list[TurnSelectionRead] = []
    for entry in _entries(turn.selection.get("selected", [])):
        cid = str(entry.get("candidate_id"))
        candidate = candidates.get(cid)
        if candidate is None:
            continue
        kind = CandidateKind(candidate["kind"])
        result = results.get(cid)
        outcome = CandidateOutcome(result["outcome"]) if result else None
        ref = uuid.UUID(str(result["ref"])) if result and result.get("ref") else None
        out.append(
            TurnSelectionRead(
                candidate_id=cid,
                item_key=str(candidate["item_key"]),
                kind=kind,
                label=str(candidate["label"]),
                reason_code=SelectionReason(entry["reason_code"]),
                defer_until=_when(entry.get("defer_until")),
                outcome=outcome,
                outcome_label=copy.DESK_OUTCOME_LABELS[outcome.value] if outcome else None,
                approval_id=ref if kind is CandidateKind.PROPOSE_APPROVAL else None,
                task_id=ref if kind is CandidateKind.ASK_PERSON else None,
            )
        )
    return out


def _entries(selected: Sequence[Any]) -> list[dict[str, Any]]:
    return [s for s in selected if isinstance(s, dict)]
