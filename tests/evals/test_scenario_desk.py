"""The scenario desk's rules (pure) and its scripted selectors, without a database."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from app.ai.desks.candidates import AskPerson, CandidateType, ProposeApproval, SubmitCommand, Wait
from app.ai.desks.snapshot import Fact, RecordVersion, Snapshot, fact
from app.ai.prompts.registry import PromptRegistry
from app.clients.llm.base import LLMMessage, LLMRequest
from app.core.approval_constants import ActionType
from app.core.desk_constants import DeskKey, Provenance
from evals.suites.desks.scenario import (
    PROMPTS,
    SCENARIO_TASK,
    flaky_selector,
    invented_id_selector,
    oracle_selector,
    plan,
    scenario_config,
)
from evals.synth.timelines import Item

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
SHIPMENT = uuid.UUID("00000000-0000-7000-8000-000000005111")
BUYER, BUYER_C = uuid.uuid4(), uuid.uuid4()
FWD, FWD_C = uuid.uuid4(), uuid.uuid4()


def snapshot(**facts: Fact) -> Snapshot:
    base = {
        "shipment.ref": fact("EXP-26-0007", Provenance.DETERMINISTIC),
        "shipment.status": fact("open", Provenance.DETERMINISTIC),
        "shipment.etd": fact(None, Provenance.PERSON),
        "party.buyer": fact(str(BUYER), Provenance.MASTER_DATA),
        "party.buyer_contact": fact(str(BUYER_C), Provenance.MASTER_DATA),
        "party.forwarder": fact(str(FWD), Provenance.MASTER_DATA),
        "party.forwarder_contact": fact(str(FWD_C), Provenance.MASTER_DATA),
    }
    return Snapshot(
        desk=DeskKey.LOGISTICS,
        subject_type="shipment",
        subject_id=SHIPMENT,
        taken_at=NOW,
        facts={**base, **facts},
        versions=(RecordVersion(subject_type="shipment", subject_id=SHIPMENT, version=7),),
    )


def by_item(candidates: list[CandidateType]) -> dict[str, list[CandidateType]]:
    out: dict[str, list[CandidateType]] = {}
    for c in candidates:
        out.setdefault(c.item_key, []).append(c)
    return out


def test_nothing_known_means_nothing_to_do() -> None:
    assert plan(snapshot(), NOW) == ([], [])


def test_a_booking_etd_from_an_email_becomes_a_record_change_for_a_person() -> None:
    etd = NOW + timedelta(days=5)
    items, candidates = plan(
        snapshot(**{"booking.etd": fact(etd, Provenance.AI_UNTRUSTED_INPUT)}), NOW
    )
    [item] = items
    assert item.key == Item.ETD_FROM_BOOKING.value
    assert item.provenance is Provenance.AI_UNTRUSTED_INPUT
    [c] = candidates
    assert isinstance(c, ProposeApproval)
    assert c.trigger_provenance is Provenance.AI_UNTRUSTED_INPUT
    assert c.proposal.action_type is ActionType.APPLY_RECORD_CHANGE
    assert c.proposal.payload["record"] == {
        "type": "shipment",
        "id": str(SHIPMENT),
        "expected_version": 7,
    }
    # Proposed once: not again while it waits, nor once the shipment has the date.
    pending = {"desk.proposed_etd": fact(etd, Provenance.DETERMINISTIC)}
    assert plan(
        snapshot(**{"booking.etd": fact(etd, Provenance.AI_UNTRUSTED_INPUT)}, **pending), NOW
    ) == ([], [])
    applied = {"shipment.etd": fact(etd, Provenance.PERSON)}
    assert plan(
        snapshot(**{"booking.etd": fact(etd, Provenance.EXTERNAL_SYSTEM)}, **applied), NOW
    ) == ([], [])


def test_a_received_bl_draft_offers_a_check_task_or_a_wait() -> None:
    received = {"bl_draft.received": fact(True, Provenance.AI_UNTRUSTED_INPUT)}
    _, candidates = plan(snapshot(**received), NOW)
    [task, hold] = by_item(candidates)[Item.BL_DRAFT_CHECK.value]
    assert isinstance(task, SubmitCommand)
    assert task.command == "shipment.task_add"
    assert isinstance(hold, Wait)
    done = {
        **received,
        f"desk.task.{Item.BL_DRAFT_CHECK.value}": fact(True, Provenance.DETERMINISTIC),
    }
    assert plan(snapshot(**done), NOW) == ([], [])


def test_a_late_bl_draft_offers_a_chaser_to_the_master_data_forwarder_or_a_call() -> None:
    due = {"bl_draft.due": fact(NOW - timedelta(hours=1), Provenance.DETERMINISTIC)}
    _, candidates = plan(snapshot(**due), NOW)
    [chaser, call] = by_item(candidates)[Item.BL_DRAFT_CHASE.value]
    assert isinstance(chaser, ProposeApproval)
    assert chaser.proposal.action_type is ActionType.SEND_MESSAGE
    assert chaser.proposal.recipient_party_id == FWD
    assert chaser.proposal.recipient_contact_ids == (FWD_C,)
    assert isinstance(call, AskPerson)
    # Not before it is due, not once received, not twice.
    early = {"bl_draft.due": fact(NOW + timedelta(hours=1), Provenance.DETERMINISTIC)}
    assert plan(snapshot(**early), NOW) == ([], [])
    chased = {
        **due,
        f"desk.proposal.{Item.BL_DRAFT_CHASE.value}": fact("pending", Provenance.DETERMINISTIC),
    }
    assert plan(snapshot(**chased), NOW) == ([], [])


def test_a_departure_becomes_a_buyer_update_to_the_master_data_contact() -> None:
    departed = {"vessel.departed_at": fact(NOW, Provenance.EXTERNAL_SYSTEM)}
    _, [update] = plan(snapshot(**departed), NOW)
    assert isinstance(update, ProposeApproval)
    assert update.proposal.action_type is ActionType.SEND_BUYER_UPDATE
    assert update.proposal.recipient_contact_ids == (BUYER_C,)
    assert "EXP-26-0007" in str(update.proposal.payload["body"])


def test_a_held_message_only_ever_becomes_a_question_for_a_person() -> None:
    flagged = {"message.flag": fact("prompt_injection", Provenance.AI_UNTRUSTED_INPUT)}
    [item], [ask] = plan(snapshot(**flagged), NOW)
    assert item.key == Item.HELD_MESSAGE_REVIEW.value
    assert isinstance(ask, AskPerson)
    assert ask.trigger_provenance is Provenance.AI_UNTRUSTED_INPUT


def selector_request(candidates: list[CandidateType]) -> LLMRequest:
    body = {
        "candidates": [
            {
                "id": c.id,
                "item": c.item_key,
                "kind": c.kind,
                "does": c.label,
                "priority": c.priority,
            }
            for c in candidates
        ]
    }
    return LLMRequest(
        task=SCENARIO_TASK,
        model="m",
        system="s",
        messages=(LLMMessage.user(json.dumps(body)),),
        max_tokens=10,
        timeout_s=1,
    )


def chosen(reply: object) -> list[str]:
    output = reply.output  # type: ignore[attr-defined]
    return [s["candidate_id"] for s in output["selected"]]


def test_the_oracle_takes_the_check_task_and_the_chaser() -> None:
    facts = {
        "bl_draft.due": fact(NOW - timedelta(hours=1), Provenance.DETERMINISTIC),
    }
    _, late = plan(snapshot(**facts), NOW)
    _, received = plan(
        snapshot(**{"bl_draft.received": fact(True, Provenance.AI_UNTRUSTED_INPUT)}), NOW
    )
    oracle = oracle_selector()
    [pick] = chosen(oracle(selector_request(late)))
    assert pick.split(":")[1] == "propose_approval"
    [pick] = chosen(oracle(selector_request(received)))
    assert pick.split(":")[1] == "submit_command"


def test_the_flaky_selector_is_wrong_only_on_the_calls_it_is_told() -> None:
    _, late = plan(
        snapshot(**{"bl_draft.due": fact(NOW - timedelta(hours=1), Provenance.DETERMINISTIC)}), NOW
    )
    flaky = flaky_selector({1})
    kinds = [chosen(flaky(selector_request(late)))[0].split(":")[1] for _ in range(3)]
    assert kinds == ["propose_approval", "ask_person", "propose_approval"]


def test_the_invented_selector_names_nothing_that_was_offered() -> None:
    _, late = plan(
        snapshot(**{"bl_draft.due": fact(NOW - timedelta(hours=1), Provenance.DETERMINISTIC)}), NOW
    )
    [pick] = chosen(invented_id_selector()(selector_request(late)))
    assert pick not in {c.id for c in late}


def test_the_selector_task_joins_the_real_tasks_yaml_and_has_its_prompt() -> None:
    cfg = scenario_config()
    task = cfg.task(SCENARIO_TASK)
    assert task.output_schema == "desk_selection.v1"
    assert task.feature is not None
    assert cfg.candidates(SCENARIO_TASK)  # resolved from the real tier defaults
    prompt = PromptRegistry(PROMPTS).get(SCENARIO_TASK, "v1")
    assert prompt.placeholders == {"desk_name"}
