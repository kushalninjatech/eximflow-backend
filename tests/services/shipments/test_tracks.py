"""The status-track machines (ADR 0071): every manual move on every track, its guards, the
cross-track guards, derived moves from each module's facts, the shipment lifecycle, options."""

from __future__ import annotations

import dataclasses
import itertools
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.shipment_constants import (
    PARALLEL_TRACKS,
    TRACK_PATHS,
    TRACK_STATES,
    DocumentsState,
    MilestoneCode,
    MoneyState,
    OpsState,
    RegulatoryState,
    ShipmentStatus,
    Track,
    TrackChangeSource,
)
from app.core.shipment_status import TrackSnapshot, position
from app.services.shipments import tracks
from app.services.shipments.tracks import (
    GuardFailedError,
    IllegalTransitionError,
    Requirement,
    ShipmentOnHoldError,
    TrackFacts,
    decide,
    derive,
    options,
    requirements,
    supported,
)

M = MilestoneCode
Op, D, Y, R = OpsState, DocumentsState, MoneyState, RegulatoryState
ALL_MILESTONES = frozenset(MilestoneCode)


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


def facts(snapshot: TrackSnapshot | None = None, **kw: Any) -> TrackFacts:
    return TrackFacts(snapshot=snapshot or snap(), **kw)


# Facts under which every requirement of every state holds (nothing outstanding, all paid).
READY: dict[str, Any] = {
    "line_count": 1,
    "has_confirmed_booking": True,
    "milestones_done": ALL_MILESTONES,
    "required_documents": 3,
    "documents_started": 3,
    "invoices": 1,
    "invoices_with_payment": 1,
    "invoices_paid": 1,
    "realisations": 1,
    "realisations_complete": 1,
}


def ready(snapshot: TrackSnapshot) -> TrackFacts:
    return facts(snapshot, **READY)


def with_state(track: Track, state: str, **kw: Any) -> TrackSnapshot:
    field = {Track.OPS: "ops", Track.DOCUMENTS: "documents", Track.MONEY: "money"}.get(
        track, "regulatory"
    )
    values: dict[str, Any] = {
        Track.OPS: Op,
        Track.DOCUMENTS: D,
        Track.MONEY: Y,
        Track.REGULATORY: R,
    }
    # Cross-track guards hold: regulatory cleared, operations sailed, money realised.
    base = {
        "ops": Op.SAILED,
        "regulatory": R.CLEARED,
        "money": Y.REALISED,
        "realisation_required": True,
    }
    base[field] = values[track](state)
    return snap(**{**base, **kw})


# ---------------------------------------------------------------- every manual move


PAIRS = [
    (track, a, b)
    for track in PARALLEL_TRACKS
    for a, b in itertools.permutations(TRACK_STATES[track], 2)
]


@pytest.mark.parametrize(("track", "from_", "to"), PAIRS)
def test_every_manual_move_with_ready_facts(track: Track, from_: str, to: str) -> None:
    """With every fact in place: forward moves are allowed, backward moves (and moves into or
    out of `not_applicable`) need a reason, and backward moves the facts contradict are refused."""
    snapshot = with_state(track, from_)
    f = ready(snapshot)
    path = TRACK_PATHS[track]
    side = R.NOT_APPLICABLE.value
    backward = from_ in path and to in path and position(track, to) < position(track, from_)
    if backward or side in (from_, to):
        with pytest.raises(GuardFailedError) as exc:
            decide(f, track, to, None)
        assert exc.value.missing == (Requirement.REASON,)
    if backward:
        # The facts prove the furthest state; going back below it is refused.
        furthest = supported(f.with_snapshot(dataclasses.replace(snapshot)), track)
        if position(track, furthest) > position(track, to):
            with pytest.raises(GuardFailedError) as exc:
                decide(f, track, to, "correction")
            assert exc.value.missing[0].startswith(f"facts:{track.value}:")
            return
    move = decide(f, track, to, "correction")
    assert (move.track, move.from_state, move.to_state) == (track, from_, to)
    assert move.source is TrackChangeSource.MANUAL


@pytest.mark.parametrize(("track", "from_", "to"), PAIRS)
def test_every_backward_move_allowed_when_no_facts(track: Track, from_: str, to: str) -> None:
    path = TRACK_PATHS[track]
    if not (from_ in path and to in path and position(track, to) < position(track, from_)):
        return
    f = facts(with_state(track, from_))
    move = decide(f, track, to, "typo")
    assert move.reason == "typo"


@pytest.mark.parametrize("track", PARALLEL_TRACKS)
def test_moving_to_the_same_state_is_illegal(track: Track) -> None:
    state = TRACK_STATES[track][0]
    with pytest.raises(IllegalTransitionError):
        decide(ready(with_state(track, state)), track, state, None)


@pytest.mark.parametrize("track", PARALLEL_TRACKS)
def test_unknown_state_is_illegal(track: Track) -> None:
    with pytest.raises(IllegalTransitionError):
        decide(ready(snap()), track, "teleported", None)


@pytest.mark.parametrize("status", [ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED])
@pytest.mark.parametrize("track", PARALLEL_TRACKS)
def test_terminal_shipments_refuse_track_moves(status: ShipmentStatus, track: Track) -> None:
    to = TRACK_PATHS[track][1]
    with pytest.raises(IllegalTransitionError):
        decide(ready(snap(status=status)), track, to, "x")


@pytest.mark.parametrize("track", PARALLEL_TRACKS)
def test_tracks_are_frozen_on_hold(track: Track) -> None:
    to = TRACK_PATHS[track][1]
    with pytest.raises(ShipmentOnHoldError):
        decide(ready(snap(status=ShipmentStatus.ON_HOLD)), track, to, "x")


def test_whitespace_reason_counts_as_none() -> None:
    with pytest.raises(GuardFailedError):
        decide(facts(snap(ops=Op.BOOKED)), Track.OPS, Op.PLANNING, "   ")
    move = decide(facts(snap(ops=Op.BOOKED)), Track.OPS, Op.PLANNING, "  rolled  ")
    assert move.reason == "rolled"


# ---------------------------------------------------------------- guards per state


def test_booked_needs_cargo_lines_and_a_confirmed_booking() -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(), Track.OPS, Op.BOOKED)
    assert exc.value.missing == (Requirement.CARGO_LINES, Requirement.CONFIRMED_BOOKING)
    assert decide(facts(line_count=1, has_confirmed_booking=True), Track.OPS, Op.BOOKED)


@pytest.mark.parametrize("to", [Op.CARGO_READY, Op.GATED_IN])
def test_cargo_ready_and_gated_in_are_a_persons_word(to: OpsState) -> None:
    assert decide(facts(snap(ops=Op.BOOKED)), Track.OPS, to).to_state == to


def test_export_sailed_needs_the_milestone_and_regulatory_cleared() -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(snap(ops=Op.GATED_IN)), Track.OPS, Op.SAILED)
    assert exc.value.missing == (
        Requirement.milestone(M.SAILED),
        Requirement.track(Track.REGULATORY, R.CLEARED),
    )
    done = frozenset({M.SAILED})
    with pytest.raises(GuardFailedError):
        decide(facts(snap(ops=Op.GATED_IN), milestones_done=done), Track.OPS, Op.SAILED)
    for regulatory in (R.CLEARED, R.POST_SHIPMENT, R.COMPLETE, R.NOT_APPLICABLE):
        f = facts(snap(ops=Op.GATED_IN, regulatory=regulatory), milestones_done=done)
        assert decide(f, Track.OPS, Op.SAILED).to_state == Op.SAILED


def test_import_sailed_needs_only_the_milestone() -> None:
    f = facts(
        snap(ops=Op.GATED_IN, trade_direction=TradeDirection.IMPORT),
        milestones_done=frozenset({M.SAILED}),
    )
    assert decide(f, Track.OPS, Op.SAILED).to_state == Op.SAILED


def test_arrived_needs_the_arrived_milestone() -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(snap(ops=Op.SAILED)), Track.OPS, Op.ARRIVED)
    assert exc.value.missing == (Requirement.milestone(M.ARRIVED),)


@pytest.mark.parametrize("milestone", [M.ARRIVED, M.DELIVERED])
def test_export_delivered_needs_arrival_or_delivery(milestone: MilestoneCode) -> None:
    with pytest.raises(GuardFailedError):
        decide(facts(snap(ops=Op.ARRIVED)), Track.OPS, Op.DELIVERED)
    f = facts(snap(ops=Op.ARRIVED), milestones_done=frozenset({milestone}))
    assert decide(f, Track.OPS, Op.DELIVERED).to_state == Op.DELIVERED


def test_import_delivered_needs_import_clearance() -> None:
    f = facts(
        snap(ops=Op.ARRIVED, trade_direction=TradeDirection.IMPORT),
        milestones_done=frozenset({M.ARRIVED}),
    )
    with pytest.raises(GuardFailedError) as exc:
        decide(f, Track.OPS, Op.DELIVERED)
    assert exc.value.missing == (Requirement.track(Track.REGULATORY, R.CLEARED),)
    cleared = f.with_snapshot(dataclasses.replace(f.snapshot, regulatory=R.CLEARED))
    assert decide(cleared, Track.OPS, Op.DELIVERED)


def test_documents_in_progress_is_a_persons_word() -> None:
    assert decide(facts(), Track.DOCUMENTS, D.IN_PROGRESS).to_state == D.IN_PROGRESS


def test_documents_approved_needs_every_mandatory_document() -> None:
    f = facts(documents_outstanding=("CI", "BL"))
    with pytest.raises(GuardFailedError) as exc:
        decide(f, Track.DOCUMENTS, D.APPROVED)
    assert exc.value.missing == (Requirement.document("CI"), Requirement.document("BL"))
    assert decide(facts(), Track.DOCUMENTS, D.APPROVED)


def test_export_documents_released_needs_the_cargo_sailed() -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(snap(documents=D.APPROVED, ops=Op.GATED_IN)), Track.DOCUMENTS, D.RELEASED)
    assert exc.value.missing == (Requirement.track(Track.OPS, Op.SAILED),)
    f = facts(snap(documents=D.APPROVED, ops=Op.SAILED))
    assert decide(f, Track.DOCUMENTS, D.RELEASED)
    imported = facts(snap(documents=D.APPROVED, trade_direction=TradeDirection.IMPORT))
    assert decide(imported, Track.DOCUMENTS, D.RELEASED)


@pytest.mark.parametrize(
    ("to", "kw", "missing"),
    [
        (Y.INVOICED, {}, (Requirement.INVOICE,)),
        (Y.PARTLY_PAID, {"invoices": 1}, (Requirement.PAYMENT,)),
        (Y.PAID, {}, (Requirement.INVOICE,)),
        (Y.PAID, {"invoices": 2, "invoices_paid": 1}, (Requirement.INVOICES_PAID,)),
    ],
)
def test_export_money_follows_the_receivables(
    to: MoneyState, kw: dict[str, int], missing: tuple[str, ...]
) -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(**kw), Track.MONEY, to)
    assert exc.value.missing == missing


@pytest.mark.parametrize("to", [Y.INVOICED, Y.PARTLY_PAID, Y.PAID])
def test_import_money_is_moved_by_hand(to: MoneyState) -> None:
    f = facts(snap(trade_direction=TradeDirection.IMPORT))
    assert decide(f, Track.MONEY, to).to_state == to


def test_realised_needs_the_pack_and_every_realisation_complete() -> None:
    with pytest.raises(IllegalTransitionError):
        decide(facts(snap(money=Y.PAID), invoices=1, invoices_paid=1), Track.MONEY, Y.REALISED)
    s = snap(money=Y.PAID, realisation_required=True)
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(s, invoices=1, invoices_paid=1, realisations=2, realisations_complete=1),
               Track.MONEY, Y.REALISED)  # fmt: skip
    assert exc.value.missing == (Requirement.REALISATION,)
    f = facts(s, invoices=1, invoices_paid=1, realisations=2, realisations_complete=2)
    assert decide(f, Track.MONEY, Y.REALISED).to_state == Y.REALISED


def test_regulatory_filed_needs_the_pre_shipment_documents() -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(pre_shipment_outstanding=("CI", "PL")), Track.REGULATORY, R.FILED)
    assert exc.value.missing == (Requirement.document("CI"), Requirement.document("PL"))
    # Documents due later (the BL) don't block the filing.
    assert decide(facts(documents_outstanding=("BL",)), Track.REGULATORY, R.FILED)


@pytest.mark.parametrize(
    ("direction", "milestone"),
    [(TradeDirection.EXPORT, M.CUSTOMS_CLEARED), (TradeDirection.IMPORT, M.IMPORT_CLEARED)],
)
def test_cleared_needs_the_clearance_milestone_of_its_direction(
    direction: TradeDirection, milestone: MilestoneCode
) -> None:
    s = snap(regulatory=R.FILED, trade_direction=direction)
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(s), Track.REGULATORY, R.CLEARED)
    assert exc.value.missing == (Requirement.milestone(milestone),)
    assert decide(facts(s, milestones_done=frozenset({milestone})), Track.REGULATORY, R.CLEARED)


def test_cleared_still_needs_the_documents_filing_needed() -> None:
    f = facts(milestones_done=ALL_MILESTONES, pre_shipment_outstanding=("CI",))
    with pytest.raises(GuardFailedError) as exc:
        decide(f, Track.REGULATORY, R.CLEARED)
    assert exc.value.missing == (Requirement.document("CI"),)


def test_post_shipment_needs_the_cargo_sailed_for_exports() -> None:
    s = snap(regulatory=R.CLEARED, ops=Op.GATED_IN)
    f = facts(s, milestones_done=ALL_MILESTONES)
    with pytest.raises(GuardFailedError) as exc:
        decide(f, Track.REGULATORY, R.POST_SHIPMENT)
    assert exc.value.missing == (Requirement.track(Track.OPS, Op.SAILED),)


def test_complete_needs_realisation_and_settled_incentive_claims() -> None:
    s = snap(regulatory=R.POST_SHIPMENT, ops=Op.SAILED, realisation_required=True)
    f = facts(s, milestones_done=ALL_MILESTONES, incentive_claims_open=1)
    with pytest.raises(GuardFailedError) as exc:
        decide(f, Track.REGULATORY, R.COMPLETE)
    assert exc.value.missing == (
        Requirement.track(Track.MONEY, Y.REALISED),
        Requirement.INCENTIVE_CLAIMS,
    )
    done = f.with_snapshot(dataclasses.replace(s, money=Y.REALISED))
    done = dataclasses.replace(done, incentive_claims_open=0)
    assert decide(done, Track.REGULATORY, R.COMPLETE)


def test_not_applicable_needs_a_reason_and_counts_as_cleared() -> None:
    with pytest.raises(GuardFailedError):
        decide(facts(), Track.REGULATORY, R.NOT_APPLICABLE)
    move = decide(facts(), Track.REGULATORY, R.NOT_APPLICABLE, "Domestic transfer")
    assert move.to_state == R.NOT_APPLICABLE
    # Leaving it needs a reason too, and the target's requirements.
    na = snap(regulatory=R.NOT_APPLICABLE)
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(na), Track.REGULATORY, R.CLEARED, "it does apply")
    assert exc.value.missing == (Requirement.milestone(M.CUSTOMS_CLEARED),)
    assert decide(facts(na), Track.REGULATORY, R.FILED, "it does apply")


# ---------------------------------------------------------------- the shipment lifecycle


STATUS_EDGES = {
    (ShipmentStatus.OPEN, ShipmentStatus.ON_HOLD),
    (ShipmentStatus.OPEN, ShipmentStatus.CANCELLED),
    (ShipmentStatus.OPEN, ShipmentStatus.CLOSED),
    (ShipmentStatus.ON_HOLD, ShipmentStatus.OPEN),
    (ShipmentStatus.ON_HOLD, ShipmentStatus.CANCELLED),
}
COMPLETE = snap(ops=Op.DELIVERED, documents=D.RELEASED, money=Y.PAID, regulatory=R.NOT_APPLICABLE)


@pytest.mark.parametrize(("from_", "to"), list(itertools.permutations(ShipmentStatus, 2)))
def test_every_status_pair(from_: ShipmentStatus, to: ShipmentStatus) -> None:
    f = facts(dataclasses.replace(COMPLETE, status=from_))
    if (from_, to) not in STATUS_EDGES:
        with pytest.raises(IllegalTransitionError):
            decide(f, Track.SHIPMENT, to, "reason")
        return
    move = decide(f, Track.SHIPMENT, to, "reason")
    assert (move.from_state, move.to_state) == (from_, to)


@pytest.mark.parametrize("to", [ShipmentStatus.ON_HOLD, ShipmentStatus.CANCELLED])
def test_hold_and_cancel_need_a_reason(to: ShipmentStatus) -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(), Track.SHIPMENT, to, " ")
    assert exc.value.missing == (Requirement.REASON,)


def test_resume_needs_no_reason() -> None:
    f = facts(snap(status=ShipmentStatus.ON_HOLD))
    assert decide(f, Track.SHIPMENT, ShipmentStatus.OPEN).to_state == ShipmentStatus.OPEN


def test_closing_needs_all_four_tracks_complete() -> None:
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(), Track.SHIPMENT, ShipmentStatus.CLOSED)
    assert exc.value.missing == tuple(Requirement.complete(t) for t in PARALLEL_TRACKS)
    realising = dataclasses.replace(COMPLETE, realisation_required=True)
    with pytest.raises(GuardFailedError) as exc:
        decide(facts(realising), Track.SHIPMENT, ShipmentStatus.CLOSED)
    # The refusal also names what is still owed after shipment (ADR 0105).
    assert exc.value.missing == (Requirement.complete(Track.MONEY), Requirement.REALISATION)
    assert decide(facts(COMPLETE), Track.SHIPMENT, ShipmentStatus.CLOSED)


# ---------------------------------------------------------------- derived moves


def moved(f: TrackFacts) -> dict[Track, str]:
    return {m.track: m.to_state for m in derive(f)}


def test_nothing_derives_from_no_facts() -> None:
    assert derive(facts()) == ()


def test_confirmed_booking_with_cargo_books() -> None:
    assert moved(facts(line_count=1, has_confirmed_booking=True)) == {Track.OPS: Op.BOOKED}
    assert moved(facts(has_confirmed_booking=True)) == {}


@pytest.mark.parametrize(
    ("milestone", "expected"),
    [
        (M.CARGO_READY, Op.CARGO_READY),
        (M.STUFFED, Op.CARGO_READY),
        (M.GATE_IN, Op.GATED_IN),
        (M.LOADED, Op.GATED_IN),
    ],
)
def test_milestones_move_operations(milestone: MilestoneCode, expected: OpsState) -> None:
    f = facts(snap(ops=Op.BOOKED), milestones_done=frozenset({milestone}))
    assert moved(f) == {Track.OPS: expected}


def test_sailed_milestone_without_clearance_stops_at_gated_in() -> None:
    """A later state's evidence proves the earlier ones; the sailed guard holds it back."""
    f = facts(snap(ops=Op.BOOKED), milestones_done=frozenset({M.SAILED}))
    assert moved(f) == {Track.OPS: Op.GATED_IN}


def test_clearance_and_sailing_cascade_across_tracks() -> None:
    f = facts(
        snap(ops=Op.BOOKED, regulatory=R.FILED),
        milestones_done=frozenset({M.CUSTOMS_CLEARED, M.SAILED}),
        required_documents=2,
        documents_started=1,
        documents_outstanding=("BL",),
    )
    moves = {m.track: m for m in derive(f)}
    assert moves[Track.OPS].to_state == Op.SAILED
    assert moves[Track.OPS].evidence == (Requirement.milestone(M.SAILED),)
    # No obligations after shipment (no realisation, no claims): regulatory completes.
    assert moves[Track.REGULATORY].to_state == R.COMPLETE
    assert moves[Track.DOCUMENTS].to_state == D.IN_PROGRESS
    assert all(m.source is TrackChangeSource.DERIVED for m in moves.values())


def test_realisation_pack_keeps_regulatory_post_shipment() -> None:
    f = facts(
        snap(ops=Op.GATED_IN, regulatory=R.CLEARED, realisation_required=True),
        milestones_done=frozenset({M.CUSTOMS_CLEARED, M.SAILED}),
    )
    assert moved(f) == {Track.OPS: Op.SAILED, Track.REGULATORY: R.POST_SHIPMENT}


def test_open_incentive_claim_keeps_regulatory_post_shipment() -> None:
    f = facts(
        snap(ops=Op.SAILED, regulatory=R.CLEARED),
        milestones_done=frozenset({M.CUSTOMS_CLEARED, M.SAILED}),
        incentive_claims_open=1,
    )
    assert moved(f) == {Track.REGULATORY: R.POST_SHIPMENT}


def test_clearance_without_documents_does_not_clear() -> None:
    f = facts(milestones_done=frozenset({M.CUSTOMS_CLEARED}), pre_shipment_outstanding=("CI",))
    assert Track.REGULATORY not in moved(f)


def test_import_clearance_and_delivery() -> None:
    f = facts(
        snap(ops=Op.SAILED, trade_direction=TradeDirection.IMPORT),
        milestones_done=frozenset({M.ARRIVED, M.IMPORT_CLEARED, M.DELIVERED}),
    )
    assert moved(f) == {Track.OPS: Op.DELIVERED, Track.REGULATORY: R.COMPLETE}


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"documents_started": 1, "required_documents": 2, "documents_outstanding": ("CI",)},
         D.IN_PROGRESS),
        ({"documents_started": 2, "required_documents": 2}, D.APPROVED),
        ({"required_documents": 0}, None),
    ],
)  # fmt: skip
def test_documents_follow_the_required_documents(
    kw: dict[str, Any], expected: DocumentsState | None
) -> None:
    assert moved(facts(**kw)).get(Track.DOCUMENTS) == expected


def test_documents_released_from_docs_to_bank_once_approved_and_sailed() -> None:
    done = frozenset({M.DOCS_TO_BANK})
    f = facts(snap(ops=Op.SAILED), milestones_done=done, required_documents=1, documents_started=1)
    assert moved(f).get(Track.DOCUMENTS) == D.RELEASED
    early = facts(snap(ops=Op.BOOKED), milestones_done=done, required_documents=1)
    assert moved(early).get(Track.DOCUMENTS) == D.APPROVED


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"invoices": 1}, Y.INVOICED),
        ({"invoices": 2, "invoices_with_payment": 1}, Y.PARTLY_PAID),
        ({"invoices": 2, "invoices_with_payment": 2, "invoices_paid": 2}, Y.PAID),
        ({"invoices": 1, "invoices_paid": 1, "realisations": 1, "realisations_complete": 1},
         Y.PAID),
    ],
)  # fmt: skip
def test_money_follows_the_receivables(kw: dict[str, int], expected: MoneyState) -> None:
    assert moved(facts(**kw)) == {Track.MONEY: expected}


def test_money_realised_when_the_pack_realises() -> None:
    s = snap(realisation_required=True)
    paid = {"invoices": 1, "invoices_with_payment": 1, "invoices_paid": 1}
    assert moved(facts(s, **paid, realisations=1)) == {Track.MONEY: Y.PAID}
    done = facts(s, **paid, realisations=1, realisations_complete=1)
    assert moved(done) == {Track.MONEY: Y.REALISED}


def test_derived_moves_never_go_backwards() -> None:
    f = facts(snap(ops=Op.SAILED, documents=D.RELEASED, money=Y.PAID, regulatory=R.COMPLETE))
    assert derive(f) == ()


def test_not_applicable_regulatory_is_left_alone() -> None:
    f = facts(snap(regulatory=R.NOT_APPLICABLE), milestones_done=ALL_MILESTONES)
    assert Track.REGULATORY not in moved(f)


@pytest.mark.parametrize("status", [ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED])
def test_terminal_shipments_derive_nothing(status: ShipmentStatus) -> None:
    assert derive(ready(snap(status=status))) == ()


def test_on_hold_shipments_still_follow_their_facts() -> None:
    f = facts(snap(status=ShipmentStatus.ON_HOLD), invoices=1)
    assert moved(f) == {Track.MONEY: Y.INVOICED}


def test_after_derivation_no_track_is_behind_its_facts() -> None:
    f = ready(snap(realisation_required=True))
    after = tracks.apply_moves(f.snapshot, derive(f))
    settled = f.with_snapshot(after)
    for track in PARALLEL_TRACKS:
        assert supported(settled, track) == after.state(track)
    assert derive(settled) == ()


def test_requirements_of_the_first_state_are_empty() -> None:
    for track in PARALLEL_TRACKS:
        assert requirements(facts(), track, TRACK_PATHS[track][0]) == ()


# ---------------------------------------------------------------- options for the dialog


def test_options_list_every_other_state_with_what_it_needs() -> None:
    opts = {(o.track, o.to): o for o in options(facts(snap(ops=Op.BOOKED)))}
    sailed = opts[(Track.OPS, Op.SAILED)]
    assert not sailed.allowed
    assert Requirement.milestone(M.SAILED) in sailed.missing
    back = opts[(Track.OPS, Op.PLANNING)]
    assert back.allowed
    assert back.backward
    assert back.needs_reason
    assert opts[(Track.REGULATORY, R.NOT_APPLICABLE)].needs_reason
    assert opts[(Track.SHIPMENT, ShipmentStatus.ON_HOLD)].needs_reason
    assert (Track.MONEY, Y.REALISED) not in opts  # the pack doesn't realise
    assert (Track.SHIPMENT, ShipmentStatus.OPEN) not in opts


def test_options_on_hold_offer_only_resume_and_cancel() -> None:
    opts = options(facts(snap(status=ShipmentStatus.ON_HOLD)))
    assert {(o.track, o.to) for o in opts} == {
        (Track.SHIPMENT, ShipmentStatus.OPEN),
        (Track.SHIPMENT, ShipmentStatus.CANCELLED),
    }


@pytest.mark.parametrize("status", [ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED])
def test_options_of_terminal_shipments_are_empty(status: ShipmentStatus) -> None:
    assert options(ready(snap(status=status))) == ()
