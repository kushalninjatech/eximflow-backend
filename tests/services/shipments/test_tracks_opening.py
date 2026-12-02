"""A shipment's opening balance (ADR 0113): set once on a shipment whose tracks never moved, with
states that fit together; each move is an `opening_balance` move with the reason, no evidence."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.shipment_constants import (
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentStatus,
    Track,
    TrackChangeSource,
)
from app.core.shipment_status import TrackSnapshot
from app.services.shipments import tracks
from app.services.shipments.tracks import (
    GuardFailedError,
    IllegalTransitionError,
    Requirement,
    TrackFacts,
    opening_conflicts,
    opening_moves,
)

Op, D, Y, R = OpsState, DocumentsState, MoneyState, RegulatoryState
IMPORT = TradeDirection.IMPORT


def snap(**kw: Any) -> TrackSnapshot:
    base: dict[str, Any] = {
        "status": ShipmentStatus.OPEN,
        "ops": Op.PLANNING,
        "documents": D.NOT_STARTED,
        "money": Y.NOT_INVOICED,
        "regulatory": R.NOT_STARTED,
        "trade_direction": TradeDirection.EXPORT,
        "realisation_required": False,
    }
    return TrackSnapshot(**{**base, **kw})


def facts(**kw: Any) -> TrackFacts:
    return TrackFacts(snapshot=snap(**kw))


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        (snap(), ()),
        (snap(ops=Op.SAILED, regulatory=R.CLEARED), ()),
        (snap(ops=Op.SAILED, regulatory=R.NOT_APPLICABLE), ()),
        (snap(ops=Op.ARRIVED, regulatory=R.FILED), (Requirement.track(Track.REGULATORY, R.CLEARED),)),
        (snap(ops=Op.BOOKED, documents=D.RELEASED), (Requirement.track(Track.OPS, Op.SAILED),)),
        (
            snap(ops=Op.GATED_IN, regulatory=R.POST_SHIPMENT),
            (Requirement.track(Track.OPS, Op.SAILED),),
        ),
        (snap(ops=Op.DELIVERED, regulatory=R.NOT_STARTED, trade_direction=IMPORT),
         (Requirement.track(Track.REGULATORY, R.CLEARED),)),
        # An import sails without clearing at origin; documents may be released any time.
        (snap(ops=Op.SAILED, documents=D.RELEASED, trade_direction=IMPORT), ()),
        (
            snap(ops=Op.SAILED, regulatory=R.COMPLETE, realisation_required=True),
            (Requirement.track(Track.MONEY, Y.REALISED),),
        ),
        (
            snap(ops=Op.SAILED, regulatory=R.COMPLETE, money=Y.REALISED, realisation_required=True),
            (),
        ),
    ],
)  # fmt: skip
def test_conflicts(snapshot: TrackSnapshot, expected: tuple[str, ...]) -> None:
    assert opening_conflicts(snapshot) == expected


def test_moves_are_opening_balance_moves_with_the_reason() -> None:
    moves = opening_moves(
        facts(),
        {Track.OPS: Op.SAILED, Track.REGULATORY: R.CLEARED, Track.DOCUMENTS: D.NOT_STARTED},
        "Imported from book.xlsx",
    )
    assert [(m.track, m.from_state, m.to_state) for m in moves] == [
        (Track.OPS, "planning", "sailed"),
        (Track.REGULATORY, "not_started", "cleared"),
    ]
    assert {m.source for m in moves} == {TrackChangeSource.OPENING_BALANCE}
    assert {m.reason for m in moves} == {"Imported from book.xlsx"}
    assert all(m.evidence == () for m in moves)


def test_nothing_to_move() -> None:
    assert opening_moves(facts(), {Track.OPS: Op.PLANNING}, "x") == ()


@pytest.mark.parametrize(
    "kw",
    [
        {"ops": Op.BOOKED},
        {"money": Y.INVOICED},
        {"status": ShipmentStatus.ON_HOLD},
        {"status": ShipmentStatus.CLOSED},
    ],
)
def test_only_a_shipment_that_never_moved(kw: dict[str, Any]) -> None:
    with pytest.raises(IllegalTransitionError):
        opening_moves(facts(**kw), {Track.OPS: Op.SAILED, Track.REGULATORY: R.CLEARED}, "x")


def test_realised_only_where_the_pack_realises() -> None:
    with pytest.raises(IllegalTransitionError):
        opening_moves(facts(), {Track.MONEY: Y.REALISED}, "x")
    moves = opening_moves(facts(realisation_required=True), {Track.MONEY: Y.REALISED}, "x")
    assert moves[0].to_state == "realised"


def test_states_that_contradict_each_other() -> None:
    with pytest.raises(GuardFailedError) as exc:
        opening_moves(facts(), {Track.OPS: Op.SAILED}, "x")
    assert exc.value.missing == (Requirement.track(Track.REGULATORY, R.CLEARED),)


def test_the_shipment_status_is_not_part_of_it() -> None:
    with pytest.raises(IllegalTransitionError):
        opening_moves(facts(), {Track.SHIPMENT: ShipmentStatus.CLOSED.value}, "x")


def test_initial_states() -> None:
    assert tracks.INITIAL_STATES == {
        Track.OPS: "planning",
        Track.DOCUMENTS: "not_started",
        Track.MONEY: "not_invoiced",
        Track.REGULATORY: "not_started",
    }
