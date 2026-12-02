"""Comparators per shadow job (ADR 0212): pure decisions over a run and what the person did."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.core.intake_constants import IntakeIntent
from app.core.shadow import OBSERVE_WINDOW, ShadowJob, Verdict
from app.repositories.shadow import (
    PersonField,
    PersonMessage,
    PersonPayment,
    QuoteLineView,
    QuoteView,
    ThreadLink,
)
from app.services.shadow.comparators import COMPARATORS
from app.services.shadow.comparators.base import Comparison, RunView, by_rate
from app.services.shadow.comparators.document_reading import DocumentReadingComparator
from app.services.shadow.comparators.freight_quote_reading import FreightQuoteReadingComparator
from app.services.shadow.comparators.intake_intent import IntakeIntentComparator, PersonAction
from app.services.shadow.comparators.intake_linking import IntakeLinkingComparator
from app.services.shadow.comparators.messages import (
    BuyerUpdatesComparator,
    FollowUpsComparator,
    MessageObservation,
)
from app.services.shadow.comparators.payment_matching import PaymentMatchingComparator

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
SOON = T0 + timedelta(hours=1)


def run(job: ShadowJob, output: dict[str, Any], context: dict[str, Any] | None = None) -> RunView:
    return RunView(
        id=uuid.uuid4(),
        job=job,
        created_at=T0,
        observe_until=T0 + OBSERVE_WINDOW[job],
        output=output,
        context=context or {},
    )


def after_window(job: ShadowJob) -> datetime:
    return T0 + OBSERVE_WINDOW[job] + timedelta(seconds=1)


def test_every_job_has_a_comparator_for_itself() -> None:
    assert set(COMPARATORS) == set(ShadowJob)
    assert all(c.job is job for job, c in COMPARATORS.items())


@pytest.mark.parametrize(
    ("matched", "scored", "extra", "verdict"),
    [
        (3, 3, 0, Verdict.MATCH),
        (3, 3, 1, Verdict.PARTIAL),
        (1, 3, 0, Verdict.PARTIAL),
        (0, 3, 0, Verdict.MISS),
        (0, 0, 0, Verdict.NO_HUMAN_ACTION),
    ],
)
def test_by_rate(matched: int, scored: int, extra: int, verdict: Verdict) -> None:
    assert by_rate(matched, scored, extra_misses=extra) is verdict


def test_comparison_counts_fields() -> None:
    c = Comparison(Verdict.PARTIAL, field_scores={"a": 1.0, "b": 0.0, "c": 1.0})
    assert (c.fields_scored, c.fields_matched) == (3, 2)


# ---------------------------------------------------------------- document reading


def field(
    key: str, value: str, status: str = "needs_review", row: int | None = None
) -> dict[str, Any]:
    return {"key": key, "row": row, "value": value, "normalized": None, "status": status}


def person(key: str, value: str | None, at: datetime = SOON, row: int | None = None) -> PersonField:
    return PersonField(key, row, value, None, at)


DOC = ShadowJob.DOCUMENT_READING
reading = DocumentReadingComparator()


def test_reading_waits_until_reviewed_then_closes_unreviewed() -> None:
    r = run(DOC, {"fields": [field("bl.number", "MSKU123")]})
    assert reading.compare(r, [], now=SOON) is None
    closed = reading.compare(r, [], now=after_window(DOC))
    assert closed is not None
    assert closed.verdict is Verdict.NO_HUMAN_ACTION


def test_reading_all_fields_equal_is_a_match_ignoring_case_and_spacing() -> None:
    r = run(DOC, {"fields": [field("bl.number", "MSKU 123"), field("bl.vessel", "Maersk  Elba")]})
    c = reading.compare(
        r, [person("bl.number", "msku 123"), person("bl.vessel", "MAERSK ELBA")], now=SOON
    )
    assert c is not None
    assert c.verdict is Verdict.MATCH
    assert c.field_scores == {"bl.number": 1.0, "bl.vessel": 1.0}
    assert not c.critical_error


def test_reading_waits_while_the_person_is_still_entering() -> None:
    r = run(DOC, {"fields": [field("a", "1"), field("b", "2")]})
    assert reading.compare(r, [person("a", "1")], now=SOON + timedelta(hours=1)) is None
    settled = reading.compare(r, [person("a", "1")], now=SOON + timedelta(days=3))
    assert settled is not None
    assert settled.verdict is Verdict.MATCH
    assert settled.details["not_entered"] == ["b"]


def test_a_wrong_auto_accepted_field_is_critical() -> None:
    r = run(DOC, {"fields": [field("inv.total", "100", "auto_accepted"), field("inv.no", "7")]})
    c = reading.compare(r, [person("inv.total", "1000"), person("inv.no", "7")], now=SOON)
    assert c is not None
    assert c.verdict is Verdict.PARTIAL
    assert c.critical_error
    assert c.details["critical_fields"] == ["inv.total"]


def test_a_wrong_field_that_needed_review_is_not_critical() -> None:
    r = run(DOC, {"fields": [field("inv.total", "100")]})
    c = reading.compare(r, [person("inv.total", "1000")], now=SOON)
    assert c is not None
    assert c.verdict is Verdict.MISS
    assert not c.critical_error


def test_fields_the_ai_missed_make_it_partial() -> None:
    r = run(DOC, {"fields": [field("a", "1")]})
    c = reading.compare(r, [person("a", "1"), person("b", "2")], now=SOON)
    assert c is not None
    assert c.verdict is Verdict.PARTIAL
    assert c.details["missed"] == ["b"]


def test_rows_are_compared_per_row_and_normalised_values_win() -> None:
    r = run(
        DOC,
        {
            "fields": [
                {**field("line.qty", "1,000", row=0), "normalized": {"value": "1000"}},
                field("line.qty", "5", row=1),
            ]
        },
    )
    p0 = PersonField("line.qty", 0, "1000", {"value": "1000"}, SOON)
    c = reading.compare(r, [p0, person("line.qty", "6", row=1)], now=SOON)
    assert c is not None
    assert c.field_scores == {"line.qty[0]": 1.0, "line.qty[1]": 0.0}


def test_only_other_fields_entered_is_nothing_to_compare() -> None:
    r = run(DOC, {"fields": [field("a", "1")]})
    c = reading.compare(r, [person("z", "9")], now=after_window(DOC))
    assert c is not None
    assert c.verdict is Verdict.NO_HUMAN_ACTION


# ---------------------------------------------------------------- linking

LINK = ShadowJob.INTAKE_LINKING
linking = IntakeLinkingComparator()
X, Y = uuid.uuid4(), uuid.uuid4()
USER = uuid.uuid4()


def link_run(decision: str, target: uuid.UUID | None, candidates: list[uuid.UUID]) -> RunView:
    return run(
        LINK,
        {
            "decision": decision,
            "target_id": str(target) if target else None,
            "candidates": [str(c) for c in candidates],
        },
        {"thread_id": str(uuid.uuid4())},
    )


def linked(
    target: uuid.UUID | None, status: str = "linked", by: uuid.UUID | None = USER
) -> ThreadLink:
    return ThreadLink(status, target, by, SOON)


@pytest.mark.parametrize(
    ("decision", "target", "person_target", "status", "verdict", "critical"),
    [
        ("auto_linked", X, X, "linked", Verdict.MATCH, False),
        ("auto_linked", X, Y, "linked", Verdict.MISS, True),
        ("auto_linked", X, None, "ignored", Verdict.FALSE_POSITIVE, False),
        ("needs_linking", None, X, "linked", Verdict.PARTIAL, False),
        ("needs_linking", None, Y, "linked", Verdict.MISS, False),
        ("needs_linking", None, None, "ignored", Verdict.MATCH, False),
        ("not_linked_held", None, X, "linked", Verdict.PARTIAL, False),
    ],
)
def test_linking(
    decision: str,
    target: uuid.UUID | None,
    person_target: uuid.UUID | None,
    status: str,
    verdict: Verdict,
    critical: bool,
) -> None:
    c = linking.compare(link_run(decision, target, [X, Y]), linked(person_target, status), now=SOON)
    assert c is not None
    assert c.verdict is verdict
    assert c.critical_error is critical


def test_linking_waits_for_a_person_and_ignores_links_nobody_made() -> None:
    r = link_run("auto_linked", X, [X])
    assert linking.compare(r, linked(None, "needs_linking", None), now=SOON) is None
    assert linking.compare(r, linked(X, "linked", None), now=SOON) is None  # not a person
    gone = linking.compare(r, None, now=SOON)
    assert gone is not None
    assert gone.verdict is Verdict.NO_HUMAN_ACTION
    closed = linking.compare(r, linked(None, "needs_linking", None), now=after_window(LINK))
    assert closed is not None
    assert closed.verdict is Verdict.NO_HUMAN_ACTION


# ---------------------------------------------------------------- intent

INTENT = ShadowJob.INTAKE_INTENT
intent = IntakeIntentComparator()


def act(kind: str, *intents: IntakeIntent, at: datetime = SOON) -> PersonAction:
    return PersonAction(at, kind, frozenset(intents))


def test_intent_matches_the_first_action() -> None:
    r = run(INTENT, {"intent": "rfq", "secondary_intents": []})
    c = intent.compare(r, [act("enquiry", IntakeIntent.RFQ)], now=SOON)
    assert c is not None
    assert c.verdict is Verdict.MATCH
    assert c.human_action_at == SOON


def test_intent_answered_later_or_by_a_secondary_intent_is_partial() -> None:
    r = run(INTENT, {"intent": "rfq", "secondary_intents": ["query"]})
    later = [
        act("reply", IntakeIntent.QUERY),
        act("enquiry", IntakeIntent.RFQ, at=SOON + timedelta(hours=2)),
    ]
    c = intent.compare(r, later, now=SOON)
    assert c is not None
    assert c.verdict is Verdict.PARTIAL
    secondary = intent.compare(r, [act("reply", IntakeIntent.QUERY)], now=SOON)
    assert secondary is not None
    assert secondary.verdict is Verdict.PARTIAL


def test_intent_miss_and_no_action() -> None:
    r = run(INTENT, {"intent": "bl_draft", "secondary_intents": []})
    c = intent.compare(r, [act("payment", IntakeIntent.PAYMENT_ADVICE)], now=SOON)
    assert c is not None
    assert c.verdict is Verdict.MISS
    assert intent.compare(r, [], now=SOON) is None
    closed = intent.compare(r, [], now=after_window(INTENT))
    assert closed is not None
    assert closed.verdict is Verdict.NO_HUMAN_ACTION


# ---------------------------------------------------------------- follow-ups and buyer updates

FU = ShadowJob.FOLLOW_UPS
follow_ups = FollowUpsComparator()
updates = BuyerUpdatesComparator()


def message(at: datetime) -> PersonMessage:
    return PersonMessage(at, "shipment", uuid.uuid4(), "send_message")


@pytest.mark.parametrize(
    ("offset", "verdict"),
    [
        (timedelta(hours=-20), Verdict.MATCH),
        (timedelta(hours=23), Verdict.MATCH),
        (timedelta(hours=30), Verdict.PARTIAL),
    ],
)
def test_follow_up_timing(offset: timedelta, verdict: Verdict) -> None:
    c = follow_ups.compare(run(FU, {}), MessageObservation([message(T0 + offset)]), now=SOON)
    assert c is not None
    assert c.verdict is verdict


def test_follow_up_item_arriving_first_was_not_needed() -> None:
    obs = MessageObservation(
        [message(T0 + timedelta(hours=10))], arrived_at=T0 + timedelta(hours=2)
    )
    c = follow_ups.compare(run(FU, {}), obs, now=SOON)
    assert c is not None
    assert c.verdict is Verdict.FALSE_POSITIVE
    assert c.details["reason"] == "item_arrived"
    alone = follow_ups.compare(
        run(FU, {}), MessageObservation([], T0 + timedelta(hours=1)), now=SOON
    )
    assert alone is not None
    assert alone.verdict is Verdict.FALSE_POSITIVE


def test_follow_up_chase_before_arrival_counts() -> None:
    obs = MessageObservation([message(T0 + timedelta(hours=1))], arrived_at=T0 + timedelta(hours=5))
    c = follow_ups.compare(run(FU, {}), obs, now=SOON)
    assert c is not None
    assert c.verdict is Verdict.MATCH


def test_follow_up_nothing_waits_then_no_human_action() -> None:
    assert follow_ups.compare(run(FU, {}), MessageObservation([]), now=SOON) is None
    c = follow_ups.compare(run(FU, {}), MessageObservation([]), now=after_window(FU))
    assert c is not None
    assert c.verdict is Verdict.NO_HUMAN_ACTION


def test_buyer_update_silence_counts_against_the_ai() -> None:
    job = ShadowJob.BUYER_UPDATES
    assert updates.compare(run(job, {}), MessageObservation([]), now=SOON) is None
    c = updates.compare(run(job, {}), MessageObservation([]), now=after_window(job))
    assert c is not None
    assert c.verdict is Verdict.FALSE_POSITIVE
    sent = updates.compare(run(job, {}), MessageObservation([message(SOON)]), now=SOON)
    assert sent is not None
    assert sent.verdict is Verdict.MATCH


# ---------------------------------------------------------------- payment matching

PAY = ShadowJob.PAYMENT_MATCHING
payments = PaymentMatchingComparator()
INV1, INV2, PAYER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def advice(**kw: Any) -> RunView:
    out: dict[str, Any] = {
        "is_payment_advice": True,
        "amount": "12450.0000",
        "currency": "USD",
        "value_date": "2026-11-30",
        "payer_party_id": str(PAYER),
        "invoices": [{"invoice_id": str(INV1), "matched_by": "reference"}],
    }
    out.update(kw)
    return run(PAY, out, {"payer_party_id": str(PAYER)})


def paid(
    amount: str = "12450", currency: str = "USD", invoices: tuple[uuid.UUID, ...] = (INV1,)
) -> PersonPayment:
    return PersonPayment(
        uuid.uuid4(),
        SOON,
        Decimal(amount),
        currency,
        date(2026, 11, 30),
        PAYER,
        None,
        frozenset(invoices),
    )


def test_payment_match_partial_and_miss() -> None:
    c = payments.compare(advice(), [paid()], now=SOON)
    assert c is not None
    assert c.verdict is Verdict.MATCH
    assert c.field_scores["invoices"] == 1.0
    wrong_invoice = payments.compare(advice(), [paid(invoices=(INV2,))], now=SOON)
    assert wrong_invoice is not None
    assert wrong_invoice.verdict is Verdict.PARTIAL
    wrong_amount = payments.compare(advice(), [paid(amount="12000")], now=SOON)
    assert wrong_amount is not None
    assert wrong_amount.verdict is Verdict.MISS
    assert not wrong_amount.critical_error


def test_payment_prefers_the_same_amount_and_waits_for_allocation() -> None:
    c = payments.compare(advice(), [paid(amount="99"), paid()], now=SOON)
    assert c is not None
    assert c.verdict is Verdict.MATCH
    assert payments.compare(advice(), [paid(invoices=())], now=SOON) is None
    unallocated = payments.compare(advice(), [paid(invoices=())], now=after_window(PAY))
    assert unallocated is not None
    assert "invoices" not in unallocated.field_scores
    assert unallocated.verdict is Verdict.MATCH


def test_payment_not_an_advice_and_no_payment() -> None:
    missed = payments.compare(advice(is_payment_advice=False), [paid()], now=SOON)
    assert missed is not None
    assert missed.verdict is Verdict.MISS
    assert payments.compare(advice(), [], now=SOON) is None
    none = payments.compare(advice(), [], now=after_window(PAY))
    assert none is not None
    assert none.verdict is Verdict.NO_HUMAN_ACTION


# ---------------------------------------------------------------- freight quote reading

FQ = ShadowJob.FREIGHT_QUOTE_READING
freight = FreightQuoteReadingComparator()


def charge(code: str, amount: str, currency: str = "USD") -> dict[str, Any]:
    return {
        "code": code,
        "side": "freight",
        "basis": "per_container",
        "unit_amount": amount,
        "currency": currency,
    }


def quote(*lines: tuple[str, str], status: str = "received") -> QuoteView:
    return QuoteView(
        status,
        "email",
        SOON,
        USER,
        tuple(QuoteLineView(c, "freight", "per_container", Decimal(a), "USD") for c, a in lines),
    )


def test_freight_same_charges_match_regardless_of_order_and_scale() -> None:
    r = run(FQ, {"charges": [charge("OFR", "1200.00"), charge("BAF", "150")]})
    c = freight.compare(r, quote(("BAF", "150.0000"), ("OFR", "1200")), now=SOON)
    assert c is not None
    assert c.verdict is Verdict.MATCH
    assert c.fields_scored == 2


def test_freight_partial_and_miss() -> None:
    r = run(FQ, {"charges": [charge("OFR", "1200"), charge("BAF", "150")]})
    partial = freight.compare(r, quote(("OFR", "1200"), ("BAF", "175")), now=SOON)
    assert partial is not None
    assert partial.verdict is Verdict.PARTIAL
    assert (partial.fields_scored, partial.fields_matched) == (3, 1)
    miss = freight.compare(run(FQ, {"charges": []}), quote(("OFR", "1200")), now=SOON)
    assert miss is not None
    assert miss.verdict is Verdict.MISS


def test_freight_waits_for_the_person_and_handles_duplicates() -> None:
    r = run(FQ, {"charges": [charge("THC", "100"), charge("THC", "100")]})
    assert freight.compare(r, quote(status="requested"), now=SOON) is None
    c = freight.compare(r, quote(("THC", "100")), now=SOON)
    assert c is not None
    assert c.verdict is Verdict.PARTIAL
    gone = freight.compare(r, None, now=SOON)
    assert gone is not None
    assert gone.verdict is Verdict.NO_HUMAN_ACTION
    closed = freight.compare(r, quote(status="requested"), now=after_window(FQ))
    assert closed is not None
    assert closed.verdict is Verdict.NO_HUMAN_ACTION
