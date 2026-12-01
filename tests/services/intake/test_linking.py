"""Link scoring matrix and decisions (ADR 0050)."""

from __future__ import annotations

import uuid

import pytest

from app.core.intake_constants import LinkDecision, LinkTargetType
from app.core.integration_constants import ReferenceKind
from app.services.intake.linking import (
    AUTO_LINK_THRESHOLD,
    LinkCandidate,
    LinkSignal,
    MatchedRef,
    decide_link,
    roll_up,
    score_candidate,
)

PARTY = uuid.uuid4()
OTHER = uuid.uuid4()


def cand(
    *refs: ReferenceKind,
    party: uuid.UUID | None = PARTY,
    active: bool = True,
    products: int = 0,
    kind: LinkTargetType = LinkTargetType.SHIPMENT,
    label: str = "EXP-0418",
    sales_order_id: uuid.UUID | None = None,
    target_id: uuid.UUID | None = None,
) -> LinkCandidate:
    return LinkCandidate(
        target_type=kind,
        target_id=target_id or uuid.uuid4(),
        label=label,
        party_id=party,
        active=active,
        matched_refs=tuple(MatchedRef(r, f"V-{r.value}") for r in refs),
        product_hits=products,
        sales_order_id=sales_order_id,
    )


@pytest.mark.parametrize(
    ("refs", "sender", "active", "products", "expected"),
    [
        # reference kind alone (no sender party), active
        ((ReferenceKind.INTERNAL,), None, True, 0, 0.905),
        ((ReferenceKind.CONTAINER,), None, True, 0, 0.8575),
        ((ReferenceKind.BOOKING,), None, True, 0, 0.8575),
        ((ReferenceKind.BILL_OF_LADING,), None, True, 0, 0.8575),
        ((ReferenceKind.PURCHASE_ORDER,), None, True, 0, 0.81),
        ((ReferenceKind.INVOICE,), None, True, 0, 0.715),
        # + same party
        ((ReferenceKind.PURCHASE_ORDER,), PARTY, True, 0, 0.8385),
        ((ReferenceKind.INVOICE,), PARTY, True, 0, 0.7578),
        # party only, product, closed, other party
        ((), PARTY, True, 0, 0.1925),
        ((), PARTY, True, 2, 0.2733),
        ((ReferenceKind.CONTAINER,), None, False, 0, 0.51),
        ((ReferenceKind.CONTAINER,), OTHER, True, 0, 0.4288),
        # two references combine
        ((ReferenceKind.CONTAINER, ReferenceKind.BOOKING), None, True, 0, 0.9786),
    ],
)
def test_score_matrix(
    refs: tuple[ReferenceKind, ...],
    sender: uuid.UUID | None,
    active: bool,
    products: int,
    expected: float,
) -> None:
    scored = score_candidate(cand(*refs, active=active, products=products), sender)
    assert scored.score == pytest.approx(expected, abs=1e-4)


def test_duplicate_reference_kinds_count_once() -> None:
    c = cand(ReferenceKind.CONTAINER, ReferenceKind.CONTAINER)
    assert score_candidate(c, None).signals.count(LinkSignal.CONTAINER) == 1


def test_scores_stay_in_range() -> None:
    every = tuple(ReferenceKind)
    assert 0 <= score_candidate(cand(*every, products=3), PARTY).score <= 1


def test_strong_unique_reference_auto_links() -> None:
    winner = cand(ReferenceKind.CONTAINER)
    result = decide_link([winner, cand()], PARTY)
    assert result.decision is LinkDecision.AUTO_LINKED
    assert result.chosen is not None
    assert result.chosen.target_id == winner.target_id
    assert result.ranked[0].score >= AUTO_LINK_THRESHOLD


def test_weak_evidence_needs_linking_with_ranked_candidates() -> None:
    a, b = cand(ReferenceKind.INVOICE), cand()
    result = decide_link([b, a], PARTY)
    assert result.decision is LinkDecision.NEEDS_LINKING
    assert result.chosen is None
    assert [c.target_id for c in result.ranked] == [a.target_id, b.target_id]


def test_two_strong_candidates_are_ambiguous() -> None:
    result = decide_link(
        [cand(ReferenceKind.CONTAINER, label="A"), cand(ReferenceKind.CONTAINER, label="B")], None
    )
    assert result.decision is LinkDecision.NEEDS_LINKING
    assert len(result.ranked) == 2


def test_no_candidates_needs_linking() -> None:
    result = decide_link([], PARTY)
    assert result.decision is LinkDecision.NEEDS_LINKING
    assert result.ranked == ()


def test_held_threads_are_never_auto_linked() -> None:
    result = decide_link([cand(ReferenceKind.CONTAINER)], None, held=True)
    assert result.decision is LinkDecision.NOT_LINKED_HELD
    assert result.chosen is None
    assert len(result.ranked) == 1


def test_already_linked_threads_keep_their_link() -> None:
    result = decide_link([cand(ReferenceKind.CONTAINER)], None, already_linked=True)
    assert result.decision is LinkDecision.ALREADY_LINKED


def test_candidates_are_capped_at_five() -> None:
    result = decide_link([cand(label=f"S{i}") for i in range(9)], PARTY)
    assert len(result.ranked) == 5


def test_sales_order_with_one_shipment_rolls_up_to_it() -> None:
    so = cand(ReferenceKind.PURCHASE_ORDER, kind=LinkTargetType.SALES_ORDER, label="SO-1")
    ship = cand(sales_order_id=so.target_id, label="EXP-1")
    rolled = roll_up([so, ship])
    assert [c.target_type for c in rolled] == [LinkTargetType.SHIPMENT]
    assert rolled[0].matched_refs == so.matched_refs
    result = decide_link([so, ship], PARTY)
    assert result.decision is LinkDecision.AUTO_LINKED
    assert result.chosen is not None
    assert result.chosen.target_id == ship.target_id


def test_sales_order_with_two_shipments_stays() -> None:
    so = cand(ReferenceKind.PURCHASE_ORDER, kind=LinkTargetType.SALES_ORDER, label="SO-1")
    ships = [cand(sales_order_id=so.target_id, label=f"EXP-{i}") for i in range(2)]
    rolled = roll_up([so, *ships])
    assert {c.target_type for c in rolled} == {LinkTargetType.SALES_ORDER, LinkTargetType.SHIPMENT}
    result = decide_link([so, *ships], PARTY)
    assert result.decision is LinkDecision.AUTO_LINKED
    assert result.chosen is not None
    assert result.chosen.target_type is LinkTargetType.SALES_ORDER


def test_shipment_of_another_order_is_untouched() -> None:
    ship = cand(ReferenceKind.CONTAINER, sales_order_id=uuid.uuid4())
    assert roll_up([ship]) == [ship]
