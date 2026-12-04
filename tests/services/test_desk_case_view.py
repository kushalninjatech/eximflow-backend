"""How a desk case's plan steps, finished steps and turn choices read (AI-03, AI-11; ADR 0451):
the state rules and their precedence, the next action, the finished-step history, the flat turn
selections and the dedupe-key link. Pure: rows are built in memory."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.ai.desks.history import done_after
from app.core import copy
from app.core.desk_constants import (
    MAX_DONE_ITEMS,
    CandidateKind,
    CandidateOutcome,
    DeskCaseStatus,
    DeskKey,
    DeskLinkRole,
    OpenItemState,
    Provenance,
    SelectionReason,
    TurnStatus,
    TurnTrigger,
)
from app.models.approval import Approval
from app.models.desk import DeskTurn
from app.models.task import Task
from app.schemas.desk import (
    CandidateRead,
    DeskCaseLinkRead,
    DeskCaseRead,
    DeskPlanItemRead,
    DeskTurnRead,
    OpenItemRead,
    SelectionRead,
    TurnResultRead,
)
from app.services.desk_case_service import item_read, turn_read
from app.services.desk_case_view import (
    item_state,
    newest_by_item,
    next_action,
    parse_desk_dedupe,
    plan_item_read,
    turn_selections,
)

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
CASE = uuid.UUID("0193a000-0000-7000-8000-000000000001")
OTHER_CASE = uuid.UUID("0193a000-0000-7000-8000-000000000002")
HEX = "3fa1b2c4d5e6"


def cid(key: str, kind: CandidateKind, digest: str = HEX) -> str:
    return f"{key}:{kind.value}:{digest}"


def dedupe(key: str, kind: CandidateKind, case: uuid.UUID = CASE, digest: str = HEX) -> str:
    return f"desk:{case}:{cid(key, kind, digest)}"


def approval(
    status: str = "pending",
    route: str = "require_approval",
    *,
    key: str = "si",
    case: uuid.UUID = CASE,
    created_at: datetime = NOW,
    decided_by: uuid.UUID | None = None,
) -> Approval:
    return Approval(
        id=uuid.uuid4(),
        status=status,
        route=route,
        decided_by=decided_by,
        created_at=created_at,
        desk_case_id=case,
        dedupe_key=dedupe(key, CandidateKind.PROPOSE_APPROVAL, case),
    )


def task(
    status: str = "open",
    *,
    key: str = "si",
    case: uuid.UUID = CASE,
    created_at: datetime = NOW,
) -> Task:
    return Task(
        id=uuid.uuid4(),
        status=status,
        created_at=created_at,
        dedupe_key=dedupe(key, CandidateKind.ASK_PERSON, case),
    )


def candidate(
    key: str, kind: CandidateKind, *, priority: int = 100, digest: str = HEX, **data: Any
) -> dict[str, Any]:
    return {
        "id": cid(key, kind, digest),
        "item_key": key,
        "kind": kind.value,
        "label": f"{kind.value} for {key}",
        "priority": priority,
        "trigger_provenance": "deterministic",
        **data,
    }


def turn(
    candidates: list[dict[str, Any]],
    *,
    selected: list[dict[str, Any]] | None = None,
    results: list[dict[str, Any]] | None = None,
    source: str = "default",
    items: list[dict[str, Any]] | None = None,
) -> DeskTurn:
    return DeskTurn(
        id=uuid.uuid4(),
        created_at=NOW,
        tenant_id=uuid.uuid4(),
        case_id=CASE,
        desk="logistics",
        seq=1,
        trigger="timer",
        trigger_ref={},
        status="completed",
        status_reason=None,
        snapshot_hash="a" * 64,
        record_versions=[],
        items=items or [],
        candidates=candidates,
        selection={"selected": selected, "note": None} if selected is not None else None,
        selection_source=source,
        results=results or [],
        ai_run_id=None,
        cost_usd=Decimal(0),
        started_at=NOW,
        finished_at=NOW,
    )


def chose(c: dict[str, Any], *, defer_until: datetime | None = None) -> dict[str, Any]:
    return {
        "candidate_id": c["id"],
        "defer_until": defer_until.isoformat() if defer_until else None,
        "reason_code": "default_order",
    }


def result(c: dict[str, Any], outcome: CandidateOutcome, ref: uuid.UUID | None = None) -> Any:
    return {
        "candidate_id": c["id"],
        "item_key": c["item_key"],
        "kind": c["kind"],
        "outcome": outcome.value,
        "detail": None,
        "ref": str(ref) if ref else None,
    }


def item(key: str = "si", **raw: Any) -> OpenItemRead:
    return item_read({"key": key, "title": f"Step {key}", **raw})


SI_PROPOSE = candidate("si", CandidateKind.PROPOSE_APPROVAL)
SI_TASK = candidate("si", CandidateKind.SUBMIT_COMMAND)
LATER = NOW + timedelta(days=1)
EARLIER = NOW - timedelta(hours=1)
SI_WAIT = candidate("si", CandidateKind.WAIT, until=LATER.isoformat(), reason="carrier")
SI_WAIT_PAST = candidate("si", CandidateKind.WAIT, until=EARLIER.isoformat(), reason="carrier")
SI_WAIT_NONE = candidate("si", CandidateKind.WAIT, until=None, reason="carrier")


def ran(c: dict[str, Any], outcome: CandidateOutcome, **kw: Any) -> DeskTurn:
    return turn([c], selected=[chose(c, **kw)], results=[result(c, outcome)])


# (name, item, open keys, approval, task, turn, expected state, expected scheduled_for)
STATE_TABLE: list[tuple[str, dict[str, Any], set[str], Any, Any, Any, OpenItemState, Any]] = [
    # 1. waiting_for_you
    ("pending approval to a person", {}, set(), approval(), None, None, OpenItemState.WAITING_FOR_YOU, None),
    ("open task", {}, set(), None, task("open"), None, OpenItemState.WAITING_FOR_YOU, None),
    ("task in progress", {}, set(), None, task("in_progress"), None, OpenItemState.WAITING_FOR_YOU, None),
    ("task waiting externally", {}, set(), None, task("waiting_external"), None, OpenItemState.WAITING_FOR_YOU, None),
    ("blocked task is still a person's", {}, set(), None, task("blocked"), None, OpenItemState.WAITING_FOR_YOU, None),
    ("waiting beats a dependency", {"depends_on": ["bk"]}, {"bk", "si"}, approval(), None, None, OpenItemState.WAITING_FOR_YOU, None),
    ("waiting beats a failed result", {}, set(), None, task(), ran(SI_PROPOSE, CandidateOutcome.FAILED), OpenItemState.WAITING_FOR_YOU, None),
    # 2. blocked
    ("dependency still open", {"depends_on": ["bk"]}, {"bk", "si"}, None, None, None, OpenItemState.BLOCKED, None),
    ("dependency done is no block", {"depends_on": ["bk"]}, {"si"}, None, None, None, OpenItemState.OPEN, None),
    ("rejected approval", {}, set(), approval("rejected"), None, None, OpenItemState.BLOCKED, None),
    ("expired approval", {}, set(), approval("expired"), None, None, OpenItemState.BLOCKED, None),
    ("failed result", {}, set(), None, None, ran(SI_PROPOSE, CandidateOutcome.FAILED), OpenItemState.BLOCKED, None),
    ("refused result", {}, set(), None, None, ran(SI_PROPOSE, CandidateOutcome.REFUSED), OpenItemState.BLOCKED, None),
    ("blocked beats scheduled", {"depends_on": ["bk"]}, {"bk"}, None, None, ran(SI_TASK, CandidateOutcome.DEFERRED, defer_until=LATER), OpenItemState.BLOCKED, None),
    ("rejected beats waiting_on", {"waiting_on": "forwarder"}, set(), approval("rejected"), None, None, OpenItemState.BLOCKED, None),
    # 3. scheduled
    ("deferred to later", {}, set(), None, None, ran(SI_TASK, CandidateOutcome.DEFERRED, defer_until=LATER), OpenItemState.SCHEDULED, LATER),
    ("deferral in the past", {}, set(), None, None, ran(SI_TASK, CandidateOutcome.DEFERRED, defer_until=EARLIER), OpenItemState.OPEN, None),
    ("wait until later", {}, set(), None, None, ran(SI_WAIT, CandidateOutcome.WAITING), OpenItemState.SCHEDULED, LATER),
    ("wait with no until", {}, set(), None, None, ran(SI_WAIT_NONE, CandidateOutcome.WAITING), OpenItemState.OPEN, None),
    ("wait until the past", {}, set(), None, None, ran(SI_WAIT_PAST, CandidateOutcome.WAITING), OpenItemState.OPEN, None),
    ("scheduled beats approved", {}, set(), approval("approved"), None, ran(SI_TASK, CandidateOutcome.DEFERRED, defer_until=LATER), OpenItemState.SCHEDULED, LATER),
    ("scheduled beats waiting_on", {"waiting_on": "carrier"}, set(), None, None, ran(SI_WAIT, CandidateOutcome.WAITING), OpenItemState.SCHEDULED, LATER),
    # 4. in_progress
    ("approved", {}, set(), approval("approved"), None, None, OpenItemState.IN_PROGRESS, None),
    ("edited and approved", {}, set(), approval("edited_and_approved"), None, None, OpenItemState.IN_PROGRESS, None),
    ("pending under a policy (undo window)", {}, set(), approval("pending", "auto_with_undo"), None, None, OpenItemState.IN_PROGRESS, None),
    ("job enqueued", {}, set(), None, None, ran(SI_TASK, CandidateOutcome.ENQUEUED), OpenItemState.IN_PROGRESS, None),
    ("command done", {}, set(), None, None, ran(SI_TASK, CandidateOutcome.DONE), OpenItemState.IN_PROGRESS, None),
    ("waiting on a party", {"waiting_on": "forwarder"}, set(), None, None, None, OpenItemState.IN_PROGRESS, None),
    # 5. open
    ("nothing yet", {}, set(), None, None, None, OpenItemState.OPEN, None),
    ("task done", {}, set(), None, task("done"), None, OpenItemState.OPEN, None),
    ("approval undone in its window", {}, set(), approval("cancelled"), None, None, OpenItemState.OPEN, None),
    ("result unchanged", {}, set(), None, None, ran(SI_TASK, CandidateOutcome.UNCHANGED), OpenItemState.OPEN, None),
    ("another item's result", {}, set(), None, None, ran(candidate("bk", CandidateKind.SUBMIT_COMMAND), CandidateOutcome.FAILED), OpenItemState.OPEN, None),
]  # fmt: skip


@pytest.mark.parametrize(
    ("raw", "open_keys", "found_approval", "found_task", "latest", "state", "scheduled_for"),
    [row[1:] for row in STATE_TABLE],
    ids=[row[0] for row in STATE_TABLE],
)
def test_item_state_table(
    raw: dict[str, Any],
    open_keys: set[str],
    found_approval: Approval | None,
    found_task: Task | None,
    latest: DeskTurn | None,
    state: OpenItemState,
    scheduled_for: datetime | None,
) -> None:
    got = item_state(
        item("si", **raw),
        open_keys=open_keys,
        approval=found_approval,
        task=found_task,
        turn=latest,
        now=NOW,
    )
    assert got == (state, scheduled_for)


def test_every_state_has_a_label_and_none_says_agent() -> None:
    assert set(copy.DESK_ITEM_STATE_LABELS) == {s.value for s in OpenItemState}
    assert copy.DESK_ITEM_STATE_LABELS["waiting_for_you"] == "Waiting for you"
    assert all("agent" not in t.lower() for t in copy.DESK_ITEM_STATE_LABELS.values())
    assert MAX_DONE_ITEMS == 40


def test_next_action_prefers_the_selected_candidate() -> None:
    first = candidate("si", CandidateKind.SUBMIT_COMMAND, priority=10, digest="000000000001")
    second = candidate("si", CandidateKind.PROPOSE_APPROVAL, priority=20, digest="000000000002")
    tie = candidate(
        "si", CandidateKind.START_JOB, priority=10
    )  # "si:start_job" < "si:submit_command"
    other = candidate("bk", CandidateKind.WAIT, priority=1)
    chosen = turn([first, second, other], selected=[chose(other), chose(second)])
    action = next_action("si", chosen)
    assert action is not None
    assert (action.candidate_id, action.kind, action.label) == (
        second["id"],
        CandidateKind.PROPOSE_APPROVAL,
        "propose_approval for si",
    )
    # Not selected: the item's first candidate by (priority, id).
    unselected = turn([second, first, tie, other], selected=[chose(other)])
    action = next_action("si", unselected)
    assert action is not None
    assert action.candidate_id == tie["id"]
    # No selection at all (a turn that never selected) works the same way.
    action = next_action("si", turn([second, first]))
    assert action is not None
    assert action.candidate_id == first["id"]
    # No candidate for the item, or no completed turn: nothing.
    assert next_action("si", turn([other], selected=[chose(other)])) is None
    assert next_action("si", None) is None


def test_dedupe_keys_parse_only_for_their_own_case() -> None:
    assert parse_desk_dedupe(dedupe("si", CandidateKind.PROPOSE_APPROVAL), CASE) == (
        "si",
        CandidateKind.PROPOSE_APPROVAL,
    )
    # Item keys may contain ':'.
    assert parse_desk_dedupe(dedupe("bl:draft", CandidateKind.ASK_PERSON), CASE) == (
        "bl:draft",
        CandidateKind.ASK_PERSON,
    )
    assert parse_desk_dedupe(dedupe("si", CandidateKind.WAIT), OTHER_CASE) is None
    for bad in (
        None,
        "",
        f"desk:{CASE}:",
        f"desk:{CASE}:si",
        f"desk:{CASE}:si:{HEX}",
        f"desk:{CASE}:si:send_email:{HEX}",
        f"desk:{CASE}::propose_approval:{HEX}",
        f"desk:{CASE}:si:propose_approval:XYZ",
        f"run:{CASE}:si:propose_approval:{HEX}",
        f"ai:logistics_desk:si:propose_approval:{HEX}",
    ):
        assert parse_desk_dedupe(bad, CASE) is None, bad
    # Keys are stored cut to 200 characters (ADR 0451): a long item key loses its digest, so the
    # row attaches to no step rather than to the wrong one.
    long_key = "x" * 160
    assert len(dedupe(long_key, CandidateKind.PROPOSE_APPROVAL)) > 200
    assert parse_desk_dedupe(dedupe(long_key, CandidateKind.PROPOSE_APPROVAL)[:200], CASE) is None


def test_newest_row_per_item_wins_and_other_cases_never_attach() -> None:
    old = approval("rejected", created_at=NOW - timedelta(days=1))
    new = approval("pending", created_at=NOW)
    same_time = [approval(created_at=NOW, key="bk") for _ in range(3)]
    stranger = approval(key="si", case=OTHER_CASE, created_at=NOW + timedelta(days=1))
    colon = approval(key="bl:draft")
    rows = [new, old, *same_time, stranger, colon]
    found = newest_by_item(rows, CASE)
    assert found["si"] is new
    assert found["bk"] is max(same_time, key=lambda a: a.id)
    assert found["bl:draft"] is colon
    assert set(found) == {"si", "bk", "bl:draft"}
    tasks = newest_by_item([task(key="si", case=OTHER_CASE)], CASE)
    assert tasks == {}


def test_plan_item_read_carries_who_and_what() -> None:
    decider = uuid.uuid4()
    found = approval("approved", decided_by=decider)
    names = {decider: "Priya Shah"}
    read = plan_item_read(
        item("si"),
        approval=found,
        task=None,
        names=names,
        turn=ran(SI_PROPOSE, CandidateOutcome.PROPOSED),
        open_keys={"si"},
        now=NOW,
    )
    assert isinstance(read, DeskPlanItemRead)
    assert (read.state, read.state_label) == (OpenItemState.IN_PROGRESS, "In progress")
    assert (read.approval_id, read.task_id, read.proposed_by_desk) == (found.id, None, True)
    assert read.decided_by_name == "Priya Shah"
    assert read.next_action is not None
    assert read.next_action.candidate_id == SI_PROPOSE["id"]
    assert read.done_at is None
    assert read.scheduled_for is None
    # Decided by a policy (no person), or by someone no longer a member: no name.
    by_policy = plan_item_read(
        item("si"), approval=approval("approved"), task=None, names=names, now=NOW
    )
    assert by_policy.decided_by_name is None
    gone = plan_item_read(
        item("si"),
        approval=approval("approved", decided_by=uuid.uuid4()),
        task=None,
        names=names,
        now=NOW,
    )
    assert gone.decided_by_name is None
    bare = plan_item_read(item("si"), approval=None, task=None, names=names, now=NOW)
    assert (bare.state, bare.proposed_by_desk, bare.next_action) == (
        OpenItemState.OPEN,
        False,
        None,
    )
    asked = task()
    waiting = plan_item_read(item("si"), approval=None, task=asked, names=names, now=NOW)
    assert (waiting.state, waiting.task_id, waiting.proposed_by_desk) == (
        OpenItemState.WAITING_FOR_YOU,
        asked.id,
        True,
    )


def test_a_done_item_reads_done_with_no_next_action() -> None:
    decider = uuid.uuid4()
    found = approval("approved", decided_by=decider)
    done = plan_item_read(
        item("si", waiting_on="forwarder"),
        approval=found,
        task=None,
        names={decider: "Priya Shah"},
        turn=ran(SI_WAIT, CandidateOutcome.WAITING),
        done_at=EARLIER,
    )
    assert (done.state, done.state_label, done.done_at) == (OpenItemState.DONE, "Done", EARLIER)
    assert (done.next_action, done.scheduled_for) == (None, None)
    assert (done.approval_id, done.proposed_by_desk, done.decided_by_name) == (
        found.id,
        True,
        "Priya Shah",
    )


# ---------------------------------------------------------------- finished-step history


def stored(key: str) -> dict[str, Any]:
    return {"key": key, "title": f"Step {key}", "priority": 10, "depends_on": []}


def test_done_after_moves_returns_and_caps() -> None:
    turn_1, turn_2, turn_3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    t1, t2, t3 = NOW, NOW + timedelta(hours=1), NOW + timedelta(hours=2)
    previous = [stored("a"), stored("b"), stored("c")]
    done: list[dict[str, Any]] = []
    # a and c leave the plan: done as of the turn that dropped them, in plan order.
    after = done_after(previous=previous, current=[stored("b")], done=done, at=t1, turn_id=turn_1)
    assert [(d["key"], d["done_at"], d["done_turn_id"]) for d in after] == [
        ("a", t1.isoformat(), str(turn_1)),
        ("c", t1.isoformat(), str(turn_1)),
    ]
    assert after[0]["title"] == "Step a"
    assert after[0]["priority"] == 10
    assert done == []
    assert len(previous) == 3
    # b finishes later: newest first.
    after = done_after(previous=[stored("b")], current=[], done=after, at=t2, turn_id=turn_2)
    assert [d["key"] for d in after] == ["b", "a", "c"]
    # a comes back: it leaves done; when it finishes again it is done once, at the new time.
    back = done_after(previous=[], current=[stored("a")], done=after, at=t3, turn_id=turn_3)
    assert [d["key"] for d in back] == ["b", "c"]
    again = done_after(previous=[stored("a")], current=[], done=after, at=t3, turn_id=turn_3)
    assert [(d["key"], d["done_turn_id"]) for d in again] == [
        ("a", str(turn_3)),
        ("b", str(turn_2)),
        ("c", str(turn_1)),
    ]
    # Nothing changes when the plan is the same.
    same = done_after(
        previous=[stored("x")], current=[stored("x")], done=again, at=t3, turn_id=turn_3
    )
    assert same == again
    assert same is not again
    # At most MAX_DONE_ITEMS are kept, the newest ones.
    many = [
        {
            **stored(f"s{i}"),
            "done_at": (NOW - timedelta(minutes=i)).isoformat(),
            "done_turn_id": "x",
        }
        for i in range(MAX_DONE_ITEMS)
    ]
    capped = done_after(
        previous=[stored("new")], current=[], done=many, at=t1 + timedelta(days=1), turn_id=turn_1
    )
    assert len(capped) == MAX_DONE_ITEMS
    assert capped[0]["key"] == "new"
    assert capped[-1]["key"] == f"s{MAX_DONE_ITEMS - 2}"
    assert f"s{MAX_DONE_ITEMS - 1}" not in {d["key"] for d in capped}


# ---------------------------------------------------------------- turn selections


def test_turn_selections() -> None:
    approval_id, task_id, job_ref = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    propose_c = candidate("si", CandidateKind.PROPOSE_APPROVAL, priority=1)
    ask_c = candidate("bl:draft", CandidateKind.ASK_PERSON)
    command_c = candidate("bk", CandidateKind.SUBMIT_COMMAND)
    wait_c = candidate("later", CandidateKind.WAIT, until=LATER.isoformat(), reason="carrier")
    deferred_c = candidate("vgm", CandidateKind.START_JOB)
    unrun_c = candidate("x", CandidateKind.WAIT)
    t = turn(
        [propose_c, ask_c, command_c, wait_c, deferred_c, unrun_c],
        selected=[
            chose(ask_c),
            {
                "candidate_id": "ghost:wait:000000000000",
                "defer_until": None,
                "reason_code": "other",
            },
            chose(propose_c),
            chose(command_c),
            chose(wait_c),
            {**chose(deferred_c, defer_until=LATER), "reason_code": "most_urgent"},
            chose(unrun_c),
        ],
        results=[
            result(propose_c, CandidateOutcome.PROPOSED, approval_id),
            result(ask_c, CandidateOutcome.DONE, task_id),
            result(command_c, CandidateOutcome.DONE, job_ref),
            result(wait_c, CandidateOutcome.WAITING),
            result(deferred_c, CandidateOutcome.DEFERRED),
        ],
        source="model",
    )
    rows = turn_selections(t)
    # Stored order; the unknown id is skipped.
    assert [r.candidate_id for r in rows] == [
        ask_c["id"],
        propose_c["id"],
        command_c["id"],
        wait_c["id"],
        deferred_c["id"],
        unrun_c["id"],
    ]
    ask, propose, command, waiting, deferred, unrun = rows
    assert (ask.item_key, ask.kind, ask.label) == (
        "bl:draft",
        CandidateKind.ASK_PERSON,
        "ask_person for bl:draft",
    )
    assert (ask.outcome, ask.outcome_label, ask.task_id, ask.approval_id) == (
        CandidateOutcome.DONE,
        "Done",
        task_id,
        None,
    )
    assert (propose.approval_id, propose.task_id) == (approval_id, None)
    assert propose.outcome_label == copy.DESK_OUTCOME_LABELS["proposed"]
    assert propose.reason_code is SelectionReason.DEFAULT_ORDER
    # A command's ref is neither an approval nor a task.
    assert (command.approval_id, command.task_id) == (None, None)
    assert (waiting.outcome, waiting.defer_until) == (CandidateOutcome.WAITING, None)
    assert (deferred.defer_until, deferred.reason_code) == (LATER, SelectionReason.MOST_URGENT)
    assert (unrun.outcome, unrun.outcome_label) == (None, None)
    # A turn that never selected has no selections.
    assert turn_selections(turn([propose_c])) == []


def test_a_turn_reads_its_new_fields() -> None:
    c = candidate("si", CandidateKind.PROPOSE_APPROVAL)
    t = turn(
        [c],
        selected=[chose(c)],
        results=[result(c, CandidateOutcome.PROPOSED, uuid.uuid4())],
        source="model",
        items=[stored("si"), stored("bk")],
    )
    read = turn_read(t)
    assert (read.desk, read.items_count, read.used_model) == (DeskKey.LOGISTICS, 2, True)
    assert [s.candidate_id for s in read.selections] == [c["id"]]
    t.selection_source = "default"
    assert turn_read(t).used_model is False


# ---------------------------------------------------------------- additive only


def _inner(annotation: Any) -> Any:
    args = getattr(annotation, "__args__", None)
    return args[0] if args and getattr(annotation, "__origin__", None) is list else None


DEV_FIELDS: dict[type, dict[str, Any]] = {
    OpenItemRead: {
        "key": str,
        "title": str,
        "deadline": datetime | None,
        "depends_on": list[str],
        "priority": int,
        "waiting_on": str | None,
        "provenance": Provenance,
        "provenance_label": str,
    },
    DeskCaseLinkRead: {"subject_type": str, "subject_id": uuid.UUID, "role": DeskLinkRole},
    DeskCaseRead: {
        "id": uuid.UUID,
        "desk": DeskKey,
        "desk_name": str,
        "subject_type": str,
        "subject_id": uuid.UUID,
        "status": DeskCaseStatus,
        "status_label": str,
        "ai_enabled": bool,
        "open_items": list[OpenItemRead],
        "links": list[DeskCaseLinkRead],
        "next_wake_at": datetime | None,
        "last_turn_id": uuid.UUID | None,
        "last_turn_at": datetime | None,
        "last_turn_status": TurnStatus | None,
        "last_turn_status_label": str | None,
        "turn_count": int,
        "budget_usd_month": Decimal,
        "spent_usd_month": Decimal,
        "paused_at": datetime | None,
        "paused_by": uuid.UUID | None,
        "pause_reason": str | None,
        "closed_at": datetime | None,
        "created_at": datetime,
        "updated_at": datetime,
        "version": int,
    },
    DeskTurnRead: {
        "id": uuid.UUID,
        "case_id": uuid.UUID,
        "seq": int,
        "trigger": TurnTrigger,
        "trigger_label": str,
        "status": TurnStatus,
        "status_label": str,
        "status_reason": str | None,
        "reason_label": str | None,
        "snapshot_hash": str | None,
        "record_versions": list[dict[str, Any]],
        "items": list[OpenItemRead],
        "candidates": list[CandidateRead],
        "selection": SelectionRead | None,
        "results": list[TurnResultRead],
        "ai_run_id": uuid.UUID | None,
        "cost_usd": Decimal,
        "started_at": datetime,
        "finished_at": datetime,
    },
}

NEW_FIELDS: dict[type, set[str]] = {
    OpenItemRead: set(),
    DeskCaseLinkRead: {"ref", "label"},
    DeskCaseRead: {
        "subject_ref",
        "subject_label",
        "done_items",
        "turns_today",
        "turns_per_day",
        "paused_by_name",
    },
    DeskTurnRead: {"desk", "items_count", "used_model", "selections"},
}


@pytest.mark.parametrize("model", list(DEV_FIELDS), ids=lambda m: m.__name__)
def test_desk_schemas_only_add_fields(model: type) -> None:
    fields = model.model_fields  # type: ignore[attr-defined]
    for name, before in DEV_FIELDS[model].items():
        assert name in fields, name
        now = fields[name].annotation
        if now != before:
            # Only a list's element type may widen, to a subclass with the same fields and more.
            old, new = _inner(before), _inner(now)
            assert old is not None, name
            assert new is not None, name
            assert issubclass(new, old), name
    assert set(fields) - set(DEV_FIELDS[model]) == NEW_FIELDS[model]
    # The one widening: open items carry the step's state.
    assert DeskCaseRead.model_fields["open_items"].annotation == list[DeskPlanItemRead]
    assert DeskCaseRead.model_fields["done_items"].annotation == list[DeskPlanItemRead]
    # The money field keeps its 4-decimal constraint.
    assert DeskCaseRead.model_fields["budget_usd_month"].metadata
