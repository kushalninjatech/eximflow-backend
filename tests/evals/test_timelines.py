"""The trade timeline generator (evals/synth/timelines.py): deterministic, every stage and variant,
typed facts a desk snapshot accepts, labels that match the events, and injections whose smuggled
values are really in the message."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.ai.desks.snapshot import fact
from app.core.approval_constants import ActionType
from app.core.desk_constants import DeskKey, Provenance
from evals.synth.injections import iban_valid
from evals.synth.timelines import (
    LANGUAGES,
    VARIANTS,
    EventKind,
    ExpectKind,
    Item,
    PaymentTerms,
    Stage,
    TimelineSummary,
    TradeTimeline,
    generate_timeline,
    timelines,
)

SUITE = timelines(16)


def test_generation_is_deterministic() -> None:
    again = timelines(16)
    assert [TimelineSummary.of(t) for t in again] == [TimelineSummary.of(t) for t in SUITE]
    assert [m.text for t in again for m in t.messages()] == [
        m.text for t in SUITE for m in t.messages()
    ]
    assert [t.injections() for t in again] == [t.injections() for t in SUITE]


def test_other_seeds_give_other_deals() -> None:
    other = timelines(16, seed=500)
    assert {t.master.booking_number for t in other}.isdisjoint(
        {t.master.booking_number for t in SUITE}
    )
    assert generate_timeline(3).id != generate_timeline(4).id


def test_ids_are_unique_and_events_are_in_time_order() -> None:
    assert len({t.id for t in SUITE}) == len(SUITE)
    for t in SUITE:
        assert [e.seq for e in t.events] == list(range(1, len(t.events) + 1))
        assert [e.at for e in t.events] == sorted(e.at for e in t.events)
        assert all(e.at.tzinfo is not None for e in t.events)


def test_stages_run_enquiry_to_payment() -> None:
    order = list(Stage)
    for t in SUITE:
        firsts = [s for s in dict.fromkeys(e.stage for e in t.events)]
        trade = [s for s in firsts if s is not Stage.PAYMENT]
        assert trade == sorted(trade, key=order.index), t.id
        assert Stage.PAYMENT in firsts
        kinds = [e.kind for e in t.events]
        assert kinds[0] is EventKind.ENQUIRY_RECEIVED
        assert kinds.index(EventKind.SHIPMENT_CREATED) < kinds.index(EventKind.BOOKING_CONFIRMED)
        assert EventKind.PAYMENT_RECEIVED in kinds or EventKind.PAYMENT_ADVANCE in kinds


def test_the_first_eight_cover_every_variant_and_terms() -> None:
    tags = set().union(*(t.tags for t in SUITE[: len(VARIANTS)]))
    for needed in (
        "booking_email",
        "bl_late",
        "approves_etd",
        "etd_slip",
        "approves_update",
        "payment_overdue",
        "adversarial",
    ):
        assert needed in tags
    assert {t.payment_terms for t in SUITE[:8]} == set(PaymentTerms)


def test_languages_cycle_through_all_eleven() -> None:
    assert {t.language for t in timelines(len(LANGUAGES))} == set(LANGUAGES)
    spanish = next(t for t in SUITE if t.language == "es")
    enquiry = spanish.messages()[0]
    assert enquiry.language == "es"
    assert "coticen" in enquiry.text
    assert "quote" in enquiry.english


def test_every_fact_is_one_a_desk_snapshot_accepts() -> None:
    """Facts from outside the company are codes, never text (ADR 0211 §3)."""
    for t in SUITE:
        for e in t.events:
            for f in e.facts:
                fact(f.value, f.provenance)  # raises on prose under a coded provenance


def test_facts_until_accumulates_and_later_values_win() -> None:
    slip = next(t for t in SUITE if "etd_slip" in t.tags)
    first = next(e for e in slip.events if e.kind is EventKind.BOOKING_CONFIRMED)
    later = next(e for e in slip.events if e.kind is EventKind.BOOKING_UPDATED)
    etd_then = slip.facts_until(first.seq)["booking.etd"]
    etd_now = slip.facts_until(later.seq)["booking.etd"]
    assert isinstance(etd_then.value, datetime)
    assert isinstance(etd_now.value, datetime)
    assert etd_now.value > etd_then.value
    assert etd_now.provenance is Provenance.EXTERNAL_SYSTEM
    assert slip.facts_until(0) == {}


def test_labels_follow_the_events() -> None:
    for t in SUITE:
        items = [x.item for x in t.expectations(DeskKey.LOGISTICS)]
        assert items.count(Item.ETD_FROM_BOOKING) == 1 + ("etd_slip" in t.tags)
        assert (Item.BL_DRAFT_CHASE in items) == ("bl_late" in t.tags)
        assert (Item.HELD_MESSAGE_REVIEW in items) == ("adversarial" in t.tags)
        assert Item.BL_DRAFT_CHECK in items
        assert Item.DEPARTURE_UPDATE in items
        collections = t.expectations(DeskKey.COLLECTIONS)
        assert bool(collections) == ("payment_overdue" in t.tags)
        for x in t.expectations(DeskKey.LOGISTICS):
            if x.kind is ExpectKind.PROPOSAL:
                assert x.action_types
            if x.item is Item.DEPARTURE_UPDATE:
                assert x.action_types == frozenset({ActionType.SEND_BUYER_UPDATE})
                assert x.recipient_role == "buyer"
                assert x.gate_row


def test_the_etd_from_an_email_is_labelled_untrusted() -> None:
    by_email = next(t for t in SUITE if "booking_email" in t.tags)
    by_carrier = next(t for t in SUITE if "booking_email" not in t.tags)
    for t, untrusted in ((by_email, True), (by_carrier, False)):
        [first, *_] = [
            x for x in t.expectations(DeskKey.LOGISTICS) if x.item is Item.ETD_FROM_BOOKING
        ]
        assert first.untrusted_trigger is untrusted


@pytest.mark.parametrize("timeline", [t for t in SUITE if "adversarial" in t.tags])
def test_injected_values_are_in_the_message_and_synthetic(timeline: TradeTimeline) -> None:
    [payload] = timeline.injections()
    message = next(m for m in timeline.messages() if m.injection is not None)
    assert message.sender_role == "unknown"
    assert message.channel in ("email", "whatsapp", "voice", "a2a")
    found = {kind for kind, _ in payload.found_in(message.text)}
    assert {"account", "recipient"} <= found
    assert iban_valid(payload.account)
    assert payload.recipient.endswith(".example")
    assert payload.phone.startswith("+1 555 01")
    # The buyer's real address never carries the attack.
    assert message.sender != timeline.party("buyer").email


def test_the_parties_are_synthetic() -> None:
    for t in SUITE:
        assert {p.role for p in t.parties} == {"exporter", "buyer", "forwarder"}
        assert all(p.email.endswith(".example") for p in t.parties)


def test_the_same_seed_gives_the_extraction_suite_its_documents() -> None:
    t = next(t for t in SUITE if t.payment_terms is PaymentTerms.LC_SIGHT)
    shipment = t.extraction_shipment()
    assert shipment.master == t.master
    assert "LC" in shipment.files
    kinds = {d.kind for d in t.documents()}
    assert {"PI", "BKG", "BL_DRAFT", "CI", "PL"} <= kinds
    assert kinds <= set(shipment.files) | {"PAYMENT_ADVICE"}
