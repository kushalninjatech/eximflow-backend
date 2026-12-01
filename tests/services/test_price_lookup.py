"""The price lookup's rules (ADR 0083): eligibility, specificity, breaks, MOQ and tie-breaks."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.core.pricing_constants import CandidateOutcome, PriceScope
from app.services.price_lookup import (
    LineFacts,
    ListFacts,
    LookupQuery,
    evaluate,
    price_for,
    scope_for,
)

D = Decimal
BUYER, OTHER = uuid.uuid4(), uuid.uuid4()
PACK_DRUM, PACK_IBC = uuid.uuid4(), uuid.uuid4()
ON = date(2026, 6, 1)


def _convert(q: Decimal, a: str, b: str) -> Decimal | None:
    factors = {"KGM": D(1), "TNE": D(1000), "XDR": D(160)}
    if a not in factors or b not in factors:
        return None
    return q * factors[a] / factors[b]


def lst(ref: str, **kw: object) -> ListFacts:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "ref": ref,
        "name": ref,
        "status": "active",
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "valid_from": date(2026, 1, 1),
        "valid_to": date(2026, 12, 31),
        "buyer_ids": frozenset(),
        "countries": frozenset(),
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    base.update(kw)
    return ListFacts(**base)  # type: ignore[arg-type]


def line(facts: ListFacts, price: str = "1.25", **kw: object) -> LineFacts:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "price_list_id": facts.id,
        "packing_id": None,
        "unit": "KGM",
        "moq": None,
        "unit_price": D(price),
        "breaks": (),
    }
    base.update(kw)
    return LineFacts(**base)  # type: ignore[arg-type]


def q(**kw: object) -> LookupQuery:
    base: dict[str, object] = {"on": ON, "unit": "KGM", "quantity": D(1000)}
    base.update(kw)
    return LookupQuery(**base)  # type: ignore[arg-type]


def test_scope_for() -> None:
    general = lst("G")
    named = lst("B", buyer_ids=frozenset({BUYER}))
    by_country = lst("C", countries=frozenset({"DE"}))
    assert scope_for(general, q()) is PriceScope.GENERAL
    assert scope_for(named, q(buyer_id=BUYER)) is PriceScope.BUYER
    assert scope_for(named, q(buyer_id=OTHER)) is None
    assert scope_for(by_country, q(buyer_id=OTHER, buyer_country="DE")) is PriceScope.COUNTRY
    assert scope_for(by_country, q()) is None


def test_breaks_pick_the_largest_reached() -> None:
    facts = lst("G")
    ln = line(facts, "1.25", breaks=((D(5000), D("1.10")), (D(1000), D("1.20"))))
    assert price_for(ln, None) == (D("1.25"), None)
    assert price_for(ln, D(999)) == (D("1.25"), None)
    assert price_for(ln, D(1000)) == (D("1.20"), D(1000))
    assert price_for(ln, D(7000)) == (D("1.10"), D(5000))


def test_buyer_list_beats_general_even_when_dearer() -> None:
    general = lst("PRL-0001")
    buyer = lst("PRL-0002", buyer_ids=frozenset({BUYER}))
    result = evaluate(
        q(buyer_id=BUYER, buyer_country="DE"),
        [general, buyer],
        [line(general, "1.00"), line(buyer, "1.30")],
        _convert,
    )
    assert result.match is not None
    assert (result.match.list.ref, result.match.scope) == ("PRL-0002", PriceScope.BUYER)
    assert [c.outcome for c in result.candidates] == [
        CandidateOutcome.MATCHED,
        CandidateOutcome.OUTRANKED,
    ]


def test_another_buyer_gets_the_general_list() -> None:
    general = lst("PRL-0001")
    buyer = lst("PRL-0002", buyer_ids=frozenset({BUYER}))
    result = evaluate(
        q(buyer_id=OTHER, buyer_country="US"),
        [general, buyer],
        [line(general), line(buyer)],
        _convert,
    )
    assert result.match is not None
    assert result.match.list.ref == "PRL-0001"
    assert result.candidates[1].outcome is CandidateOutcome.BUYER_NOT_COVERED


def test_country_list_sits_between_buyer_and_general() -> None:
    general, country = lst("G"), lst("C", countries=frozenset({"DE"}))
    result = evaluate(
        q(buyer_id=OTHER, buyer_country="DE"),
        [general, country],
        [line(general), line(country)],
        _convert,
    )
    assert result.match is not None
    assert result.match.scope is PriceScope.COUNTRY


@pytest.mark.parametrize(
    ("facts_kw", "query_kw", "outcome"),
    [
        ({"status": "draft"}, {}, CandidateOutcome.NOT_ACTIVE),
        ({"status": "inactive"}, {}, CandidateOutcome.NOT_ACTIVE),
        ({"valid_to": date(2026, 5, 31)}, {}, CandidateOutcome.NOT_VALID_ON_DATE),
        ({"valid_from": date(2026, 6, 2)}, {}, CandidateOutcome.NOT_VALID_ON_DATE),
        ({}, {"currency": "EUR"}, CandidateOutcome.CURRENCY_MISMATCH),
        ({}, {"incoterm": "CIF"}, CandidateOutcome.INCOTERM_MISMATCH),
        ({}, {"unit": "C62"}, CandidateOutcome.UNIT_NOT_CONVERTIBLE),
    ],
)
def test_each_refusal(
    facts_kw: dict[str, object], query_kw: dict[str, object], outcome: CandidateOutcome
) -> None:
    facts = lst("X", **facts_kw)
    result = evaluate(q(**query_kw), [facts], [line(facts)], _convert)
    assert result.match is None
    assert [c.outcome for c in result.candidates] == [outcome]


def test_validity_is_inclusive_and_open_ended() -> None:
    facts = lst("X", valid_from=ON, valid_to=None)
    assert evaluate(q(), [facts], [line(facts)], _convert).match is not None
    facts = lst("X", valid_from=None, valid_to=ON)
    assert evaluate(q(), [facts], [line(facts)], _convert).match is not None


def test_below_moq_is_refused_and_says_the_converted_quantity() -> None:
    facts = lst("X")
    result = evaluate(
        q(quantity=D("0.5"), unit="TNE"), [facts], [line(facts, moq=D(1000))], _convert
    )
    (c,) = result.candidates
    assert (c.outcome, c.quantity_in_line_unit) == (CandidateOutcome.BELOW_MOQ, D(500))


def test_quantity_converts_into_the_line_unit_for_breaks_and_price_per_asked_unit() -> None:
    facts = lst("X")
    ln = line(facts, "1.25", breaks=((D(5000), D("1.10")),))
    result = evaluate(q(quantity=D(6), unit="TNE"), [facts], [ln], _convert)
    m = result.match
    assert m is not None
    assert (m.quantity_in_line_unit, m.unit_price, m.break_min_quantity) == (
        D(6000),
        D("1.10"),
        D(5000),
    )
    assert m.unit_price_per_asked_unit == D("1100.0000")


def test_without_quantity_the_base_price_applies_and_moq_is_not_checked() -> None:
    facts = lst("X")
    ln = line(facts, "1.25", moq=D(1000), breaks=((D(5000), D("1.10")),))
    m = evaluate(q(quantity=None), [facts], [ln], _convert).match
    assert m is not None
    assert (m.unit_price, m.break_min_quantity) == (D("1.25"), None)


def test_packing_exact_beats_generic_and_other_packings_are_refused() -> None:
    facts = lst("X")
    generic = line(facts, "1.20")
    drum = line(facts, "1.30", packing_id=PACK_DRUM)
    ibc = line(facts, "1.10", packing_id=PACK_IBC)
    result = evaluate(q(packing_id=PACK_DRUM), [facts], [generic, drum, ibc], _convert)
    assert result.match is not None
    assert result.match.line.packing_id == PACK_DRUM
    outcomes = {c.line.id: c.outcome for c in result.candidates}
    assert outcomes[ibc.id] is CandidateOutcome.PACKING_MISMATCH
    assert outcomes[generic.id] is CandidateOutcome.OUTRANKED
    # No packing asked: the line without packing wins over packed ones.
    result = evaluate(q(), [facts], [drum, generic, ibc], _convert)
    assert result.match is not None
    assert result.match.line.id == generic.id


def test_unit_exact_beats_converted() -> None:
    facts = lst("X")
    per_kg = line(facts, "1.25")
    per_drum = line(facts, "190", unit="XDR")
    result = evaluate(q(quantity=D(1600)), [facts], [per_drum, per_kg], _convert)
    assert result.match is not None
    assert result.match.line.id == per_kg.id
    result = evaluate(q(quantity=D(10), unit="XDR"), [facts], [per_kg, per_drum], _convert)
    assert result.match is not None
    assert result.match.line.id == per_drum.id


def test_ties_go_to_the_latest_start_then_newest_list_then_id() -> None:
    older = lst("A", valid_from=date(2026, 1, 1))
    newer = lst("B", valid_from=date(2026, 3, 1))
    m = evaluate(q(), [older, newer], [line(older), line(newer)], _convert).match
    assert m is not None
    assert m.list.ref == "B"
    first = lst("C", created_at=datetime(2026, 1, 1, tzinfo=UTC))
    second = replace(first, id=uuid.uuid4(), ref="D", created_at=datetime(2026, 2, 1, tzinfo=UTC))
    m = evaluate(q(), [first, second], [line(first), line(second)], _convert).match
    assert m is not None
    assert m.list.ref == "D"
    a = lst("E")
    b = replace(a, id=uuid.uuid4(), ref="F")
    winner = max(a, b, key=lambda f: str(f.id))
    for order in ([a, b], [b, a]):
        m = evaluate(q(), order, [line(f) for f in order], _convert).match
        assert m is not None
        assert m.list.id == winner.id


def test_lines_of_unknown_lists_are_ignored() -> None:
    facts = lst("X")
    assert evaluate(q(), [], [line(facts)], _convert).candidates == ()
