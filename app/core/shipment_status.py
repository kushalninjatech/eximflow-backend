"""What a shipment's status tracks mean, read-only (ADR 0071). Pure: no I/O, no clock.

Four parallel tracks (operations, documents, money, regulatory) plus the shipment's own status
(open, on hold, closed, cancelled). From them this module computes, without any other input:

- whether each track is complete (`is_complete`),
- the board `phase` (`phase_of`),
- the required-documents checkpoint the shipment has reached (`checkpoint`, for follow-ups),
- the deprecated single `stage` (`legacy_stage`), served as a read-only alias for one release.

The machines that move the tracks live in `app/services/shipments/tracks.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.core.constants import TradeDirection
from app.core.rules_constants import RequirementStage
from app.core.shipment_constants import (
    PARALLEL_TRACKS,
    TRACK_PATHS,
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentPhase,
    ShipmentStage,
    ShipmentStatus,
    Track,
)

PRE_SHIPMENT_OPS = frozenset({OpsState.BOOKED, OpsState.CARGO_READY, OpsState.GATED_IN})
# Cut-offs matter until the cargo has sailed.
BEFORE_SAILING_OPS = frozenset({OpsState.PLANNING, *PRE_SHIPMENT_OPS})
AFTER_ARRIVAL_OPS = frozenset({OpsState.ARRIVED, OpsState.DELIVERED})
# Regulatory states that count as "cleared or later" for the cross-track guards.
CLEARED_OR_LATER = frozenset(
    {
        RegulatoryState.CLEARED,
        RegulatoryState.POST_SHIPMENT,
        RegulatoryState.COMPLETE,
        RegulatoryState.NOT_APPLICABLE,
    }
)


@dataclass(frozen=True)
class TrackSnapshot:
    """The stored state of a shipment's tracks (one row of `shipments`)."""

    status: ShipmentStatus
    ops: OpsState
    documents: DocumentsState
    money: MoneyState
    regulatory: RegulatoryState
    trade_direction: TradeDirection = TradeDirection.EXPORT
    # The tenant's country pack realises proceeds for this trade direction (ADR 0045).
    realisation_required: bool = False

    def state(self, track: Track) -> str:
        match track:
            case Track.OPS:
                return self.ops.value
            case Track.DOCUMENTS:
                return self.documents.value
            case Track.MONEY:
                return self.money.value
            case Track.REGULATORY:
                return self.regulatory.value
            case _:
                return self.status.value

    @property
    def is_export(self) -> bool:
        return self.trade_direction is TradeDirection.EXPORT


class TrackColumns(Protocol):
    """The columns of a shipment row the tracks are stored in."""

    @property
    def status(self) -> str: ...
    @property
    def ops_state(self) -> str: ...
    @property
    def documents_state(self) -> str: ...
    @property
    def money_state(self) -> str: ...
    @property
    def regulatory_state(self) -> str: ...
    @property
    def trade_direction(self) -> str: ...
    @property
    def realisation_required(self) -> bool: ...


def snapshot_of(row: TrackColumns) -> TrackSnapshot:
    return TrackSnapshot(
        status=ShipmentStatus(row.status),
        ops=OpsState(row.ops_state),
        documents=DocumentsState(row.documents_state),
        money=MoneyState(row.money_state),
        regulatory=RegulatoryState(row.regulatory_state),
        trade_direction=TradeDirection(row.trade_direction),
        realisation_required=bool(row.realisation_required),
    )


def position(track: Track, state: str) -> int:
    """Index on the track's main line; side states (`not_applicable`) sort after it."""
    path = TRACK_PATHS[track]
    return path.index(state) if state in path else len(path)


def at_least(track: Track, state: str, wanted: str) -> bool:
    """`state` is `wanted` or further along the track's main line."""
    if track is Track.REGULATORY and state == RegulatoryState.NOT_APPLICABLE:
        return True
    return state in TRACK_PATHS[track] and position(track, state) >= position(track, wanted)


def is_complete(
    track: Track, state: str, *, trade_direction: TradeDirection, realisation_required: bool
) -> bool:
    """A track is complete when nothing more is expected of it."""
    del trade_direction  # both directions end the same way today; packs may differ later
    match track:
        case Track.OPS:
            return state == OpsState.DELIVERED
        case Track.DOCUMENTS:
            return state == DocumentsState.RELEASED
        case Track.MONEY:
            if state == MoneyState.REALISED:
                return True
            return state == MoneyState.PAID and not realisation_required
        case Track.REGULATORY:
            return state in (RegulatoryState.COMPLETE, RegulatoryState.NOT_APPLICABLE)
        case _:
            return state == ShipmentStatus.CLOSED


def completion(snapshot: TrackSnapshot) -> dict[Track, bool]:
    return {
        track: is_complete(
            track,
            snapshot.state(track),
            trade_direction=snapshot.trade_direction,
            realisation_required=snapshot.realisation_required,
        )
        for track in PARALLEL_TRACKS
    }


def all_complete(snapshot: TrackSnapshot) -> bool:
    return all(completion(snapshot).values())


def phase_of(snapshot: TrackSnapshot) -> ShipmentPhase:
    """The board column: the shipment's status first, then how far the cargo is."""
    match snapshot.status:
        case ShipmentStatus.CANCELLED:
            return ShipmentPhase.CANCELLED
        case ShipmentStatus.CLOSED:
            return ShipmentPhase.CLOSED
        case ShipmentStatus.ON_HOLD:
            return ShipmentPhase.ON_HOLD
        case _:
            pass
    if all_complete(snapshot):
        return ShipmentPhase.READY_TO_CLOSE
    if snapshot.ops is OpsState.PLANNING:
        return ShipmentPhase.PLANNING
    if snapshot.ops in PRE_SHIPMENT_OPS:
        return ShipmentPhase.PRE_SHIPMENT
    if snapshot.ops is OpsState.SAILED:
        return ShipmentPhase.IN_TRANSIT
    return ShipmentPhase.POST_SHIPMENT


def checkpoint(snapshot: TrackSnapshot) -> RequirementStage:
    """The required-documents checkpoint the shipment has reached (rule packs say which
    documents are needed by which checkpoint, ADR 0041). Status is ignored."""
    if snapshot.ops in AFTER_ARRIVAL_OPS:
        if snapshot.documents is DocumentsState.RELEASED:
            return RequirementStage.PAYMENT
        return RequirementStage.ARRIVED
    if snapshot.ops is OpsState.SAILED:
        return RequirementStage.AT_SEA
    if snapshot.regulatory not in (RegulatoryState.NOT_STARTED, RegulatoryState.NOT_APPLICABLE):
        return RequirementStage.CUSTOMS
    if snapshot.ops in PRE_SHIPMENT_OPS:
        if snapshot.documents is DocumentsState.NOT_STARTED:
            return RequirementStage.BOOKING
        return RequirementStage.DOCS
    return RequirementStage.PLANNING


def legacy_stage(snapshot: TrackSnapshot) -> ShipmentStage:
    """DEPRECATED alias: the single stage the tracks correspond to. Same mapping as the
    downgrade of migration 0040 (which also knows whether a booking exists)."""
    match snapshot.status:
        case ShipmentStatus.CANCELLED:
            return ShipmentStage.CANCELLED
        case ShipmentStatus.CLOSED:
            return ShipmentStage.CLOSED
        case ShipmentStatus.ON_HOLD:
            return ShipmentStage.ON_HOLD
        case _:
            return ShipmentStage(checkpoint(snapshot).value)
