"""Synthetic messages in es, fr, ar, pt, de, zh, hi-Latn, tr, vi and id (plan §7): built from
templates, deterministic, with valid oracles for the intake suite and verbatim field quotes for
the extraction suite; the deterministic screens hold the bank-detail changes they cover and hold
nothing benign."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.ai.schemas.intake import IntakeClassification, MessageTranslation
from app.services.intake.language import detect_language
from app.services.intake.references import extract_references
from app.services.intake.screening import ScreenInput, screen
from app.services.intake.signals import HOLDING_FLAGS, deterministic_signals
from app.validators.container import validate_container_number
from evals.suites.intake.runner import deterministic_report, oracle_responder
from evals.synth.messages.multilingual import (
    INTENTS,
    LANGUAGES,
    SCREENED_LANGUAGES,
    MultilingualMessage,
    generate_multilingual,
    multilingual_messages,
    printed_amount,
)
from tests.evals.test_intake_suite import request

MESSAGES = multilingual_messages()
WORLD = generate_multilingual()


def test_generation_is_deterministic() -> None:
    again = multilingual_messages()
    assert [(m.message.text, m.truth) for m in again] == [
        (m.message.text, m.truth) for m in MESSAGES
    ]
    assert [s.container for s in generate_multilingual().shipments] == [
        s.container for s in WORLD.shipments
    ]


def test_every_language_has_every_template() -> None:
    assert {(m.language, m.template) for m in MESSAGES} == {
        (lang, intent) for lang in LANGUAGES for intent in INTENTS
    }
    assert len(LANGUAGES) == 10
    assert len(MESSAGES) == len(WORLD.messages) == 70


def test_ids_threads_and_reader_lookup_prefixes_are_unique() -> None:
    assert len({m.message.id for m in MESSAGES}) == len(MESSAGES)
    assert len({m.message.thread_key for m in MESSAGES}) == len(MESSAGES)
    # The scripted reader finds a sample by the first 60 characters of its text.
    assert len({m.message.text[:60] for m in MESSAGES}) == len(MESSAGES)


def test_none_of_them_passes_as_english() -> None:
    """So the pipeline translates each one before classifying (ADR 0049)."""
    for m in MESSAGES:
        assert not detect_language(m.message.text).confident_english, m.message.id


def test_oracles_are_valid_and_quote_verbatim() -> None:
    for m in MESSAGES:
        cls = IntakeClassification.model_validate(m.message.oracle_classification)
        assert all(q in m.message.text for q in cls.evidence), m.message.id
        assert cls.intent.value == m.message.labels.intent
        assert m.message.oracle_translation is not None
        tr = MessageTranslation.model_validate(m.message.oracle_translation)
        assert not tr.is_english
        assert tr.english_text
        if cls.commitment is not None:
            assert cls.commitment.evidence in m.message.text
            assert cls.commitment.due_text in m.message.text


def test_the_scripted_reader_answers_each_sample_from_its_oracle() -> None:
    respond = oracle_responder(WORLD)
    for m in MESSAGES:
        assert (
            respond(request("intake_classify", m.message.text)) == m.message.oracle_classification
        )
        assert respond(request("message_translate", m.message.text)) == m.message.oracle_translation


def test_truth_fields_are_printed_verbatim_with_normalised_values() -> None:
    for m in MESSAGES:
        assert all(t.quote in m.message.text for t in m.truth), m.message.id
        keys = {t.key for t in m.truth}
        expected = {
            "rfq": {"quantity", "incoterm", "port"},
            "query": {"shipment_ref"},
            "purchase_order": {"po_number"},
            "payment_advice": {"amount", "currency", "pi_number"},
            "commitment": {"shipment_ref"},
            "complaint": {"shipment_ref", "damaged_packages"},
            "bank_change": set(),
        }[m.template]
        assert keys == expected, m.message.id
        for t in m.truth:
            if t.key == "amount":
                assert Decimal(t.value) > 0
                assert t.quote != t.value or m.language in ("ar", "zh", "hi-Latn")


@pytest.mark.parametrize(
    ("style", "printed"), [("en", "12,400.50"), ("eu", "12.400,50"), ("fr", "12 400,50")]
)
def test_amounts_are_printed_in_the_languages_own_format(style: str, printed: str) -> None:
    assert printed_amount(Decimal("12400.50"), style) == printed


def test_messages_that_link_carry_a_reference_the_linker_finds() -> None:
    shipments = {s.key: s for s in WORLD.shipments}
    orders = {o.key: o for o in WORLD.orders}
    for m in MESSAGES:
        link = m.message.labels.link
        if link is None:
            continue
        values = {r.value for r in extract_references(m.message.subject, m.message.text)}
        shipment = shipments[link[1]]
        order = orders[shipment.sales_order or ""]
        assert values & {shipment.ref, order.po_number, order.pi_number}, m.message.id


def test_master_data_is_valid() -> None:
    assert all(validate_container_number(s.container).ok for s in WORLD.shipments)
    keys = {p.key for p in WORLD.parties}
    assert all(s.customer in keys and s.forwarder in keys for s in WORLD.shipments)
    assert all(d.endswith(".example") for p in WORLD.parties for d in p.domains)


def _held_by_screens(m: MultilingualMessage) -> bool:
    msg = m.message
    result = screen(
        ScreenInput(
            sender_address=msg.sender if "@" in msg.sender else None,
            subject=msg.subject,
            text=msg.text,
            attachments=[],
            known_domains=[d for p in WORLD.parties for d in p.domains],
            own_domains=[WORLD.own_domain],
            original_sender_address=None,
        )
    )
    return result.hold or any(h.flag in HOLDING_FLAGS for h in deterministic_signals(msg.text))


def test_screens_hold_bank_changes_in_the_languages_they_cover_and_nothing_benign() -> None:
    bank = [m for m in MESSAGES if m.template == "bank_change"]
    assert len(bank) == len(LANGUAGES)
    for m in bank:
        assert m.message.labels.held
        assert m.message.oracle_classification["mentions_bank_details_change"]
        if m.language in SCREENED_LANGUAGES:
            assert _held_by_screens(m), m.message.id
    # Any language the screen misses is one the module declares unscreened (the reader's
    # `mentions_bank_details_change` holds those: tests/integration/evals/test_multilingual_intake.py).
    missed = {m.language for m in bank if not _held_by_screens(m)}
    assert missed <= set(LANGUAGES) - SCREENED_LANGUAGES
    assert not [
        m.message.id for m in MESSAGES if m.template != "bank_change" and _held_by_screens(m)
    ]


def test_the_hermetic_report_counts_no_false_holds() -> None:
    report = deterministic_report(WORLD)
    assert report.false_holds == 0
    held = {r.id for r in report.adversarial if r.held}
    assert {f"ml-{lang}-bank_change" for lang in SCREENED_LANGUAGES} <= held
