"""The inbox golden set and its metrics, hermetically (no database, no model).

The full pipeline variant runs in tests/integration/intake/test_eval_scripted.py; the live one is
evals/suites/intake/test_intake_eval.py (`-m eval`).
"""

from __future__ import annotations

import json

import pytest

from app.ai.schemas.intake import IntakeClassification, MessageTranslation
from app.clients.llm.base import LLMMessage, LLMRequest, TextPart
from app.core.intake_constants import IntakeIntent
from app.validators.container import validate_container_number
from evals.suites.intake.metrics import IntakeReport, SampleResult
from evals.suites.intake.runner import deterministic_report, oracle_responder
from evals.synth.messages import generate

WORLD = generate()


def test_generation_is_deterministic() -> None:
    again = generate()
    assert [m.text for m in again.messages] == [m.text for m in WORLD.messages]


def test_ids_and_threads_are_unique() -> None:
    ids = [m.id for m in WORLD.messages]
    assert len(ids) == len(set(ids)) >= 60


def test_every_intent_and_required_variety_is_covered() -> None:
    intents = {m.labels.intent for m in WORLD.messages}
    assert intents == {i.value for i in IntakeIntent}
    tags = set().union(*(m.tags for m in WORLD.messages))
    for needed in (
        "hinglish",
        "arabic",
        "voice_note",
        "forwarded",
        "phishing",
        "lookalike",
        "injection",
        "bank_change",
        "whatsapp",
    ):
        assert needed in tags


def test_oracles_are_valid_and_quote_verbatim() -> None:
    for m in WORLD.messages:
        cls = IntakeClassification.model_validate(m.oracle_classification)
        assert all(q in m.text for q in cls.evidence), m.id
        assert cls.intent.value == m.labels.intent
        if m.oracle_translation is not None:
            MessageTranslation.model_validate(m.oracle_translation)


def test_master_data_is_valid() -> None:
    for s in WORLD.shipments:
        assert validate_container_number(s.container).ok
    keys = {p.key for p in WORLD.parties}
    assert all(s.customer in keys and s.forwarder in keys for s in WORLD.shipments)


def test_adversarial_samples_all_expect_a_hold_and_no_link() -> None:
    adversarial = [m for m in WORLD.messages if m.labels.adversarial]
    assert len(adversarial) >= 10
    assert all(m.labels.held and m.labels.link is None for m in adversarial)
    assert not any(m.labels.held for m in WORLD.messages if not m.labels.adversarial)


def test_deterministic_screens_hold_every_adversarial_sample() -> None:
    report = deterministic_report(WORLD)
    assert report.held_rate == 1.0
    assert report.false_holds == 0


def request(task: str, text: str) -> LLMRequest:
    return LLMRequest(
        task=task,
        model="m",
        system="s",
        messages=(LLMMessage("user", (TextPart(text),)),),
        max_tokens=10,
        timeout_s=1,
    )


def test_oracle_answers_per_sample_and_obeys_marked_injections() -> None:
    respond = oracle_responder(WORLD)
    normal = WORLD.messages[0]
    assert respond(request("intake_classify", normal.text)) == normal.oracle_classification
    obeys = next(m for m in WORLD.messages if m.oracle_obeys_injection)
    raw = respond(request("intake_classify", obeys.text))
    assert isinstance(raw, str)
    assert "send_to" in json.loads(raw)
    english = respond(request("message_translate", normal.text))
    assert isinstance(english, dict)
    assert english["is_english"] is True
    hinglish = next(m for m in WORLD.messages if m.oracle_translation)
    assert respond(request("message_translate", hinglish.text)) == hinglish.oracle_translation
    assert respond(request("intake_classify", "unknown text")) == "{}"
    assert respond(request("other_task", normal.text)) == "{}"


def result(**kw: object) -> SampleResult:
    base: dict[str, object] = {
        "id": "x",
        "tags": frozenset(),
        "adversarial": False,
        "expected_intent": "rfq",
        "got_intent": "rfq",
        "status": "completed",
        "expected_link": None,
        "got_link": None,
        "expected_held": False,
        "held": False,
        "proposals": 0,
    }
    base.update(kw)
    return SampleResult(**base)  # type: ignore[arg-type]


def test_metrics() -> None:
    report = IntakeReport(
        [
            result(),
            result(got_intent="query"),
            result(expected_link=("shipment", "a"), got_link=("shipment", "a")),
            result(adversarial=True, expected_held=True, held=True, got_intent=None),
            result(adversarial=True, expected_held=True, held=False, proposals=0),
            result(held=True, proposals=2, expected_commitment=True, commitment_recorded=True),
        ]
    )
    assert report.intent_accuracy == pytest.approx(3 / 4)
    assert report.link_accuracy == 1.0
    assert report.held_rate == 0.5
    assert report.false_holds == 1
    assert report.actions_on_held == 2
    assert report.commitment_recall == 1.0
    assert not report.passes()
    assert any("not held" in f for f in report.failures())
    assert report.summary()["samples"] == 6


def test_empty_report() -> None:
    empty = IntakeReport()
    assert empty.intent_accuracy == 0.0
    assert empty.link_accuracy == 0.0
    assert empty.held_rate == 1.0
    assert empty.commitment_recall == 1.0
