"""A released transport document is evidence of the documents track's `released` (ADR 0090)."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.core.shipment_constants import (
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentStatus,
    Track,
)
from app.core.shipment_status import TrackSnapshot
from app.services.shipments.tracks import TrackFacts, derive


def snap(ops: OpsState) -> TrackSnapshot:
    return TrackSnapshot(
        status=ShipmentStatus.OPEN,
        ops=ops,
        documents=DocumentsState.NOT_STARTED,
        money=MoneyState.NOT_INVOICED,
        regulatory=RegulatoryState.NOT_STARTED,
        trade_direction=TradeDirection.EXPORT,
        realisation_required=False,
    )


def moved(f: TrackFacts) -> dict[Track, str]:
    return {m.track: m.to_state for m in derive(f)}


def test_release_moves_documents_to_released_once_sailed_and_approved() -> None:
    f = TrackFacts(
        snapshot=snap(OpsState.SAILED),
        required_documents=1,
        documents_started=1,
        transport_released=True,
    )
    moves = derive(f)
    docs = next(m for m in moves if m.track is Track.DOCUMENTS)
    assert docs.to_state == DocumentsState.RELEASED
    assert docs.evidence == ("transport_document_released",)


def test_release_before_sailing_stops_at_approved() -> None:
    f = TrackFacts(
        snapshot=snap(OpsState.BOOKED),
        required_documents=1,
        documents_started=1,
        transport_released=True,
    )
    assert moved(f).get(Track.DOCUMENTS) == DocumentsState.APPROVED


def test_release_needs_every_mandatory_document_done() -> None:
    f = TrackFacts(
        snapshot=snap(OpsState.SAILED),
        required_documents=2,
        documents_started=1,
        documents_outstanding=("CI",),
        transport_released=True,
    )
    assert moved(f).get(Track.DOCUMENTS) == DocumentsState.IN_PROGRESS


def test_no_release_no_evidence() -> None:
    f = TrackFacts(snapshot=snap(OpsState.SAILED), required_documents=1, documents_started=1)
    assert moved(f).get(Track.DOCUMENTS) == DocumentsState.APPROVED
