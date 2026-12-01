"""Track facts from customs declarations and bank submissions (ADR 0101)."""

from __future__ import annotations

from app.core import copy
from app.core.constants import TradeDirection
from app.core.shipment_constants import (
    DocumentsState,
    MilestoneCode,
    OpsState,
    RegulatoryState,
    Track,
)
from app.services.shipments.tracks import Requirement, derive, requirements, supported
from tests.services.shipments.test_tracks import facts, snap

R, D, Op = RegulatoryState, DocumentsState, OpsState


def test_a_filed_declaration_moves_regulatory_to_filed() -> None:
    f = facts(snap(), customs_filed=True)
    assert supported(f, Track.REGULATORY) == R.FILED
    moves = {m.track: m for m in derive(f)}
    assert moves[Track.REGULATORY].to_state == R.FILED
    assert moves[Track.REGULATORY].evidence == (Requirement.CUSTOMS_FILED,)


def test_filing_still_needs_the_pre_shipment_documents() -> None:
    f = facts(snap(), customs_filed=True, pre_shipment_outstanding=("CI",))
    assert supported(f, Track.REGULATORY) == R.NOT_STARTED


def test_clearance_on_the_declaration_clears_without_the_milestone() -> None:
    f = facts(snap(), customs_filed=True, customs_cleared=True)
    assert supported(f, Track.REGULATORY) == R.CLEARED
    assert Requirement.milestone(MilestoneCode.CUSTOMS_CLEARED) not in requirements(
        f, Track.REGULATORY, R.CLEARED
    )
    move = {m.track: m for m in derive(f)}[Track.REGULATORY]
    assert move.evidence == (Requirement.CUSTOMS_CLEARED,)


def test_without_either_fact_the_milestone_is_what_is_missing() -> None:
    f = facts(snap())
    assert Requirement.milestone(MilestoneCode.CUSTOMS_CLEARED) in requirements(
        f, Track.REGULATORY, R.CLEARED
    )


def test_clearance_then_sailing_reaches_post_shipment_and_lets_ops_sail() -> None:
    f = facts(
        snap(ops=Op.GATED_IN),
        customs_filed=True,
        customs_cleared=True,
        milestones_done=frozenset({MilestoneCode.SAILED}),
    )
    moves = {m.track: m.to_state for m in derive(f)}
    assert moves[Track.OPS] == Op.SAILED
    assert moves[Track.REGULATORY] == R.COMPLETE


def test_import_clearance_comes_from_its_own_declarations() -> None:
    f = facts(snap(trade_direction=TradeDirection.IMPORT), customs_filed=True, customs_cleared=True)
    # Imports owe nothing after clearance here (no sailing guard, no realisation).
    assert supported(f, Track.REGULATORY) == R.COMPLETE
    assert supported(facts(snap(trade_direction=TradeDirection.IMPORT)), Track.REGULATORY) == (
        R.NOT_STARTED
    )


def test_lodging_with_a_bank_releases_the_documents_after_sailing() -> None:
    base = {
        "required_documents": 2,
        "documents_started": 2,
        "documents_lodged": True,
    }
    sailed = facts(snap(ops=Op.SAILED), **base)
    assert supported(sailed, Track.DOCUMENTS) == D.RELEASED
    move = {m.track: m for m in derive(sailed)}[Track.DOCUMENTS]
    assert move.evidence == (Requirement.BANK_LODGED,)
    # Not before the cargo sailed (exports), and not with mandatory documents outstanding.
    assert supported(facts(snap(ops=Op.BOOKED), **base), Track.DOCUMENTS) == D.APPROVED
    outstanding = facts(snap(ops=Op.SAILED), **base, documents_outstanding=("BL",))
    assert supported(outstanding, Track.DOCUMENTS) == D.IN_PROGRESS


def test_evidence_codes_have_labels() -> None:
    for code in (Requirement.CUSTOMS_FILED, Requirement.CUSTOMS_CLEARED, Requirement.BANK_LODGED):
        assert copy.requirement_label(code) != code
