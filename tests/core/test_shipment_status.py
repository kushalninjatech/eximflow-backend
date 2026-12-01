"""What the stored tracks mean (ADR 0071): completeness, phase, checkpoint, the deprecated stage."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.rules_constants import RequirementStage
from app.core.shipment_constants import (
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentPhase,
    ShipmentStage,
    ShipmentStatus,
    Track,
)
from app.core.shipment_status import (
    TrackSnapshot,
    all_complete,
    at_least,
    checkpoint,
    completion,
    is_complete,
    legacy_stage,
    phase_of,
    snapshot_of,
)

Op, D, Y, R = OpsState, DocumentsState, MoneyState, RegulatoryState


def snap(**kw: Any) -> TrackSnapshot:
    base: dict[str, Any] = {
        "status": ShipmentStatus.OPEN,
        "ops": Op.PLANNING,
        "documents": D.NOT_STARTED,
        "money": Y.NOT_INVOICED,
        "regulatory": R.NOT_STARTED,
    }
    return TrackSnapshot(**{**base, **kw})


DONE = snap(ops=Op.DELIVERED, documents=D.RELEASED, money=Y.PAID, regulatory=R.COMPLETE)


@pytest.mark.parametrize(
    ("track", "state", "realises", "expected"),
    [
        (Track.OPS, Op.ARRIVED, False, False),
        (Track.OPS, Op.DELIVERED, False, True),
        (Track.DOCUMENTS, D.APPROVED, False, False),
        (Track.DOCUMENTS, D.RELEASED, False, True),
        (Track.MONEY, Y.PAID, False, True),
        (Track.MONEY, Y.PAID, True, False),
        (Track.MONEY, Y.REALISED, True, True),
        (Track.MONEY, Y.PARTLY_PAID, False, False),
        (Track.REGULATORY, R.POST_SHIPMENT, False, False),
        (Track.REGULATORY, R.COMPLETE, False, True),
        (Track.REGULATORY, R.NOT_APPLICABLE, False, True),
        (Track.SHIPMENT, ShipmentStatus.CLOSED, False, True),
        (Track.SHIPMENT, ShipmentStatus.OPEN, False, False),
    ],
)
def test_is_complete(track: Track, state: str, realises: bool, expected: bool) -> None:
    for direction in TradeDirection:
        assert (
            is_complete(track, state, trade_direction=direction, realisation_required=realises)
            is expected
        )


def test_completion_and_all_complete() -> None:
    assert all(completion(DONE).values())
    assert all_complete(DONE)
    assert not all_complete(dataclasses.replace(DONE, realisation_required=True))


@pytest.mark.parametrize(
    ("snapshot", "phase"),
    [
        (snap(), ShipmentPhase.PLANNING),
        (snap(ops=Op.BOOKED), ShipmentPhase.PRE_SHIPMENT),
        (snap(ops=Op.CARGO_READY), ShipmentPhase.PRE_SHIPMENT),
        (snap(ops=Op.GATED_IN, regulatory=R.CLEARED), ShipmentPhase.PRE_SHIPMENT),
        (snap(ops=Op.SAILED), ShipmentPhase.IN_TRANSIT),
        (snap(ops=Op.ARRIVED), ShipmentPhase.POST_SHIPMENT),
        (dataclasses.replace(DONE, money=Y.INVOICED), ShipmentPhase.POST_SHIPMENT),
        (DONE, ShipmentPhase.READY_TO_CLOSE),
        (dataclasses.replace(DONE, status=ShipmentStatus.ON_HOLD), ShipmentPhase.ON_HOLD),
        (dataclasses.replace(DONE, status=ShipmentStatus.CLOSED), ShipmentPhase.CLOSED),
        (snap(status=ShipmentStatus.CANCELLED), ShipmentPhase.CANCELLED),
    ],
)
def test_phase(snapshot: TrackSnapshot, phase: ShipmentPhase) -> None:
    assert phase_of(snapshot) is phase


@pytest.mark.parametrize(
    ("snapshot", "point"),
    [
        (snap(), RequirementStage.PLANNING),
        (snap(documents=D.IN_PROGRESS), RequirementStage.PLANNING),
        (snap(ops=Op.BOOKED), RequirementStage.BOOKING),
        (snap(ops=Op.GATED_IN, documents=D.IN_PROGRESS), RequirementStage.DOCS),
        (snap(ops=Op.BOOKED, regulatory=R.FILED), RequirementStage.CUSTOMS),
        (snap(ops=Op.BOOKED, regulatory=R.NOT_APPLICABLE), RequirementStage.BOOKING),
        (snap(ops=Op.SAILED), RequirementStage.AT_SEA),
        (snap(ops=Op.ARRIVED), RequirementStage.ARRIVED),
        (snap(ops=Op.DELIVERED, documents=D.RELEASED), RequirementStage.PAYMENT),
    ],
)
def test_checkpoint(snapshot: TrackSnapshot, point: RequirementStage) -> None:
    assert checkpoint(snapshot) is point


@pytest.mark.parametrize(
    ("status", "stage"),
    [
        (ShipmentStatus.CANCELLED, ShipmentStage.CANCELLED),
        (ShipmentStatus.CLOSED, ShipmentStage.CLOSED),
        (ShipmentStatus.ON_HOLD, ShipmentStage.ON_HOLD),
        (ShipmentStatus.OPEN, ShipmentStage.AT_SEA),
    ],
)
def test_legacy_stage(status: ShipmentStatus, stage: ShipmentStage) -> None:
    assert legacy_stage(snap(status=status, ops=Op.SAILED)) is stage


def test_at_least() -> None:
    assert at_least(Track.OPS, Op.SAILED, Op.BOOKED)
    assert not at_least(Track.OPS, Op.BOOKED, Op.SAILED)
    assert at_least(Track.REGULATORY, R.NOT_APPLICABLE, R.CLEARED)
    assert not at_least(Track.OPS, "nowhere", Op.PLANNING)


def test_snapshot_of_a_row() -> None:
    @dataclasses.dataclass
    class Row:
        status: str = "on_hold"
        ops_state: str = "sailed"
        documents_state: str = "approved"
        money_state: str = "paid"
        regulatory_state: str = "cleared"
        trade_direction: str = "import"
        realisation_required: bool = True

    s = snapshot_of(Row())
    assert s.status is ShipmentStatus.ON_HOLD
    assert (s.ops, s.documents, s.money, s.regulatory) == (Op.SAILED, D.APPROVED, Y.PAID, R.CLEARED)
    assert s.trade_direction is TradeDirection.IMPORT
    assert not s.is_export
    assert s.state(Track.SHIPMENT) == "on_hold"
