"""Open items and candidates (ADR 0211): deterministic ids, builders and plan checks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import TypeAdapter, ValidationError

from app.ai.desks.candidates import (
    Candidate,
    CandidateType,
    OpenItem,
    PlanError,
    ProposalDraft,
    StartJob,
    SubmitCommand,
    ask_person,
    candidate_id,
    check_plan,
    propose,
    recorded,
    start_job,
    submit_command,
    wait,
)
from app.core.approval_constants import ActionType
from app.core.constants import TaskQueueName
from app.core.desk_constants import MAX_CANDIDATES, MAX_ITEMS, CandidateKind, Provenance
from app.schemas.approval import Reasoning

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
ITEM = OpenItem(key="bl_draft", title="BL draft not received", provenance=Provenance.PERSON)
SHIPMENT = str(uuid.UUID("01890000-0000-7000-8000-000000000001"))


def task_cmd(title: str, item: OpenItem = ITEM) -> SubmitCommand:
    return submit_command(
        item,
        command="shipment.task_add",
        args={"shipment_id": SHIPMENT, "task": {"title": title}},
        label="Add a task",
    )


def test_ids_are_stable_and_follow_the_parameters() -> None:
    a1 = submit_command(ITEM, command="shipment.risk_refresh", args={"x": 1}, label="Refresh")
    a2 = submit_command(ITEM, command="shipment.risk_refresh", args={"x": 1}, label="Other label")
    b = submit_command(ITEM, command="shipment.risk_refresh", args={"x": 2}, label="Refresh")
    assert a1.id == a2.id  # the label is wording, not the action
    assert a1.id != b.id
    assert a1.id.startswith("bl_draft:submit_command:")
    assert a1.trigger_provenance is Provenance.PERSON
    assert candidate_id("k", CandidateKind.WAIT, {"a": 1, "b": 2}) == candidate_id(
        "k", CandidateKind.WAIT, {"b": 2, "a": 1}
    )


def test_every_builder_makes_its_kind() -> None:
    draft = ProposalDraft(
        action_type=ActionType.FINALIZE_DOCUMENT,
        summary="Finalize the invoice",
        subject_type="document",
        subject_id=uuid.uuid4(),
        payload={"document_id": str(uuid.uuid4())},
        reasoning=Reasoning(trigger="t", reasoning="r", if_approved="i"),
    )
    made: list[CandidateType] = [
        start_job(ITEM, job="eximflow.extraction.run", label="Read it again"),
        task_cmd("Chase"),
        propose(ITEM, draft=draft, label="Finalize"),
        ask_person(ITEM, title="Call the forwarder", label="Ask a person", due_at=NOW),
        wait(ITEM, reason="waiting_on_forwarder", label="Wait", until=NOW + timedelta(hours=4)),
    ]
    kinds = [c.kind for c in made]
    assert kinds == [k.value for k in CandidateKind]
    assert len({c.id for c in made}) == 5
    adapter: TypeAdapter[CandidateType] = TypeAdapter(Candidate)
    for c in made:
        data = recorded(c)
        assert adapter.validate_python(data) == c
    assert isinstance(made[0], StartJob)
    assert made[0].queue is TaskQueueName.AI_FAST


def test_items_and_candidates_refuse_bad_shapes() -> None:
    with pytest.raises(ValidationError):
        OpenItem(key="Bad Key", title="x")
    with pytest.raises(ValidationError):
        OpenItem(key="ok", title="")
    with pytest.raises(ValidationError):
        submit_command(ITEM, command="not-a-command", args={}, label="x")
    with pytest.raises(ValidationError):
        wait(ITEM, reason="Free text reason", label="x")


def test_a_consistent_plan_passes() -> None:
    other = OpenItem(key="vgm", title="VGM missing")
    check_plan([ITEM, other], [task_cmd("a"), task_cmd("b"), task_cmd("c", other)])
    check_plan([], [])


@pytest.mark.parametrize(
    ("items", "candidates", "code"),
    [
        ([ITEM, ITEM], [], "duplicate_item"),
        ([ITEM], ["same", "same"], "duplicate_candidate"),
        ([], ["orphan"], "orphan_candidate"),
    ],
)
def test_inconsistent_plans_are_refused(
    items: list[OpenItem], candidates: list[str], code: str
) -> None:
    built = [task_cmd(t) for t in candidates]
    with pytest.raises(PlanError) as caught:
        check_plan(items, built)
    assert caught.value.code == code


def test_plans_have_limits() -> None:
    items = [OpenItem(key=f"i{n}", title="x") for n in range(MAX_ITEMS + 1)]
    with pytest.raises(PlanError) as caught:
        check_plan(items, [])
    assert caught.value.code == "too_many_items"
    many = [task_cmd(f"t{n}") for n in range(MAX_CANDIDATES + 1)]
    with pytest.raises(PlanError) as caught:
        check_plan([ITEM], many)
    assert caught.value.code == "too_many_candidates"
