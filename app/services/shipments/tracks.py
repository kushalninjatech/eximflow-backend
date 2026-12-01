"""The shipment's status-track machines (ADR 0071, amending ADR 0002 and ADR 0020). Pure: no I/O,
no clock, no database. Only `ShipmentCoordinator` calls `decide` and `derive`; it gathers the
facts under the row lock.

```
ops         planning → booked → cargo_ready → gated_in → sailed → arrived → delivered
documents   not_started → in_progress → approved → released
money       not_invoiced → invoiced → partly_paid → paid → realised (only when the pack realises)
regulatory  not_started → filed → cleared → post_shipment → complete      (+ not_applicable)
shipment    open ⇄ on_hold;  open/on_hold → cancelled (reason);  open → closed (all complete)
```

Every state has **requirements** (stable codes, shown to people when a move is refused) and most
have **evidence** (facts other modules record: milestones, a confirmed booking, required-document
statuses, invoices and payments, realisation, incentive claims). Two kinds of move:

- **derived** (`derive`): after every applied proposal the coordinator moves each track forward to
  the furthest state that has evidence and whose requirements hold. Derived moves never go
  backwards and may skip states (a SAILED milestone proves cargo ready and gated in).
- **manual** (`decide`): a person moves a track. Forward needs the target's requirements. Backward
  (a correction) needs a reason, and is refused while the recorded facts still prove a later
  state (they would move it forward again). `not_applicable` (regulatory) needs a reason.

So a track is never behind its facts: `state >= furthest supported state` always holds.

Cross-track guards replace the single stage line's guards: export `sailed` needs regulatory
`cleared`; regulatory `filed`/`cleared` need the pre-shipment documents approved or waived (the old
docs → customs guard); `released` documents need the cargo sailed (exports); an import's
`delivered` needs import clearance; closing needs all four tracks complete.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.core import copy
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
from app.core.shipment_status import (
    CLEARED_OR_LATER,
    TrackSnapshot,
    at_least,
    completion,
    position,
)

M = MilestoneCode


class Requirement:
    """What a guard can ask for. Values are stable codes returned to clients in `missing`."""

    CARGO_LINES = "cargo_lines"
    CONFIRMED_BOOKING = "confirmed_booking"
    REASON = "reason"
    INVOICE = "invoice"
    PAYMENT = "payment"
    INVOICES_PAID = "invoices_paid"
    REALISATION = "realisation"
    INCENTIVE_CLAIMS = "incentive_claims"
    # A realisation record still waits for its certificate (India: the e-BRC), ADR 0105.
    REALISATION_CERTIFICATE = "realisation_certificate"
    # Facts recorded by the customs and bank modules (ADR 0101), shown as evidence.
    CUSTOMS_FILED = "customs:filed"
    CUSTOMS_CLEARED = "customs:cleared"
    BANK_LODGED = "bank:lodged"

    @staticmethod
    def milestone(code: MilestoneCode) -> str:
        return f"milestone:{code.value}"

    @staticmethod
    def document(document_type_code: str) -> str:
        """A required document that isn't approved or waived yet (ADR 0041)."""
        return f"document:{document_type_code}"

    @staticmethod
    def track(track: Track, state: str) -> str:
        """Another track must be at `state` or further."""
        return f"track:{track.value}:{state}"

    @staticmethod
    def complete(track: Track) -> str:
        return f"track:{track.value}:complete"

    @staticmethod
    def facts(track: Track, state: str) -> str:
        """The recorded facts still prove `state`; correct them before moving back."""
        return f"facts:{track.value}:{state}"


@dataclass(frozen=True)
class TrackFacts:
    """Everything the machines look at, gathered by the coordinator under the row lock."""

    snapshot: TrackSnapshot
    line_count: int = 0
    # A current booking whose status is `confirmed`.
    has_confirmed_booking: bool = False
    # Milestones with an actual time.
    milestones_done: frozenset[MilestoneCode] = field(default_factory=frozenset)
    # Required documents (ADR 0041): how many are required, how many have a file or a waiver,
    # and the mandatory ones not approved or waived (all of them / those needed before customs).
    required_documents: int = 0
    documents_started: int = 0
    documents_outstanding: tuple[str, ...] = ()
    pre_shipment_outstanding: tuple[str, ...] = ()
    # Receivables of the shipment (not cancelled), ADR 0043.
    invoices: int = 0
    invoices_with_payment: int = 0
    invoices_paid: int = 0
    # Realisation records of its payments and incentive claims still open (ADR 0045).
    realisations: int = 0
    realisations_complete: int = 0
    incentive_claims_open: int = 0
    # A transport document (BL, AWB …) was released to the buyer or bank (ADR 0090).
    transport_released: bool = False
    # Customs declarations of the shipment's direction (ADR 0101): one filed, one cleared.
    customs_filed: bool = False
    customs_cleared: bool = False
    # A bill covering the shipment was lodged with a bank (ADR 0101).
    documents_lodged: bool = False

    def with_snapshot(self, snapshot: TrackSnapshot) -> TrackFacts:
        return dataclasses.replace(self, snapshot=snapshot)

    def done(self, *codes: MilestoneCode) -> bool:
        return any(c in self.milestones_done for c in codes)


@dataclass(frozen=True)
class TrackMove:
    """One track changing state: what the coordinator writes and records in history."""

    track: Track
    from_state: str
    to_state: str
    source: TrackChangeSource
    reason: str | None = None
    # Derived moves: the facts that proved the new state (milestone:SAILED, invoice ...).
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class TransitionOption:
    """A move a person could ask for now, and what it still needs (empty = allowed)."""

    track: Track
    to: str
    backward: bool
    needs_reason: bool
    missing: tuple[str, ...]

    @property
    def allowed(self) -> bool:
        return not self.missing or self.missing == (Requirement.REASON,)


class TransitionError(Exception):
    """Base for refused moves. `code` and `missing` are safe to show to the client."""

    code = "transition_refused"

    def __init__(self, message: str, *, missing: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.message = message
        self.missing = missing


class IllegalTransitionError(TransitionError):
    """The track has no such move (unknown state, same state, a terminal shipment ...)."""

    code = "illegal_transition"


class GuardFailedError(TransitionError):
    """The move exists but the shipment isn't ready for it (see `missing`)."""

    code = "guard_failed"


class ShipmentOnHoldError(TransitionError):
    """Tracks are frozen for manual moves while the shipment is on hold."""

    code = "shipment_on_hold"


# ---------------------------------------------------------------- evidence


def _evidence(facts: TrackFacts, track: Track, state: str) -> tuple[str, ...]:
    """Facts that directly show `state` (empty: none). Evidence of a later state also counts
    for earlier ones (see `_proven`)."""
    s = facts.snapshot
    match track:
        case Track.OPS:
            match state:
                case OpsState.BOOKED:
                    return (Requirement.CONFIRMED_BOOKING,) if facts.has_confirmed_booking else ()
                case OpsState.CARGO_READY:
                    return _milestones(facts, M.CARGO_READY, M.STUFFED)
                case OpsState.GATED_IN:
                    return _milestones(facts, M.GATE_IN, M.LOADED)
                case OpsState.SAILED:
                    return _milestones(facts, M.SAILED)
                case OpsState.ARRIVED:
                    return _milestones(facts, M.ARRIVED)
                case OpsState.DELIVERED:
                    return _milestones(facts, M.DELIVERED)
        case Track.DOCUMENTS:
            match state:
                case DocumentsState.IN_PROGRESS:
                    return ("documents_started",) if facts.documents_started > 0 else ()
                case DocumentsState.APPROVED:
                    ready = facts.required_documents > 0 and not facts.documents_outstanding
                    return ("documents_approved",) if ready else ()
                case DocumentsState.RELEASED:
                    lodged = (Requirement.BANK_LODGED,) if facts.documents_lodged else ()
                    released = ("transport_document_released",) if facts.transport_released else ()
                    return _milestones(facts, M.DOCS_TO_BANK) or lodged or released
        case Track.MONEY:
            match state:
                case MoneyState.INVOICED:
                    return (Requirement.INVOICE,) if facts.invoices > 0 else ()
                case MoneyState.PARTLY_PAID:
                    return (Requirement.PAYMENT,) if facts.invoices_with_payment > 0 else ()
                case MoneyState.PAID:
                    paid = facts.invoices > 0 and facts.invoices_paid >= facts.invoices
                    return (Requirement.INVOICES_PAID,) if paid else ()
                case MoneyState.REALISED:
                    return (Requirement.REALISATION,) if _realised(facts) else ()
        case Track.REGULATORY:
            cleared = _milestones(facts, _clearance(s)) or (
                (Requirement.CUSTOMS_CLEARED,) if facts.customs_cleared else ()
            )
            match state:
                case RegulatoryState.FILED:
                    return (Requirement.CUSTOMS_FILED,) if facts.customs_filed else ()
                case RegulatoryState.CLEARED:
                    return cleared
                case RegulatoryState.POST_SHIPMENT | RegulatoryState.COMPLETE:
                    if not cleared:
                        return ()
                    if s.is_export and not at_least(Track.OPS, s.ops, OpsState.SAILED):
                        return ()
                    return (*cleared, Requirement.track(Track.OPS, OpsState.SAILED))
        case _:
            pass
    return ()


def _milestones(facts: TrackFacts, *codes: MilestoneCode) -> tuple[str, ...]:
    return tuple(Requirement.milestone(c) for c in codes if c in facts.milestones_done)


def _clearance(s: TrackSnapshot) -> MilestoneCode:
    return M.CUSTOMS_CLEARED if s.is_export else M.IMPORT_CLEARED


def _realised(facts: TrackFacts) -> bool:
    return (
        facts.snapshot.realisation_required
        and facts.realisations > 0
        and facts.realisations_complete >= facts.realisations
        and facts.invoices > 0
        and facts.invoices_paid >= facts.invoices
    )


def _proven(facts: TrackFacts, track: Track, state: str) -> tuple[str, ...]:
    """Evidence of `state` or of any later state on the track's main line."""
    path = TRACK_PATHS[track]
    for later in path[position(track, state) :]:
        found = _evidence(facts, track, later)
        if found:
            return found
    return ()


# ---------------------------------------------------------------- requirements


def requirements(facts: TrackFacts, track: Track, to: str) -> tuple[str, ...]:
    """What `track` still needs to enter `to` (empty: nothing). Reasons are checked apart."""
    s = facts.snapshot
    missing: list[str] = []
    match track:
        case Track.OPS:
            match to:
                case OpsState.BOOKED:
                    if facts.line_count < 1:
                        missing.append(Requirement.CARGO_LINES)
                    if not facts.has_confirmed_booking:
                        missing.append(Requirement.CONFIRMED_BOOKING)
                case OpsState.SAILED:
                    if not facts.done(M.SAILED):
                        missing.append(Requirement.milestone(M.SAILED))
                    if s.is_export and s.regulatory not in CLEARED_OR_LATER:
                        missing.append(Requirement.track(Track.REGULATORY, RegulatoryState.CLEARED))
                case OpsState.ARRIVED:
                    if not facts.done(M.ARRIVED):
                        missing.append(Requirement.milestone(M.ARRIVED))
                case OpsState.DELIVERED:
                    if not facts.done(M.ARRIVED, M.DELIVERED):
                        missing.append(Requirement.milestone(M.ARRIVED))
                    if not s.is_export and s.regulatory not in CLEARED_OR_LATER:
                        missing.append(Requirement.track(Track.REGULATORY, RegulatoryState.CLEARED))
                case _:
                    pass
        case Track.DOCUMENTS:
            if to in (DocumentsState.APPROVED, DocumentsState.RELEASED):
                missing.extend(Requirement.document(c) for c in facts.documents_outstanding)
            if (
                to == DocumentsState.RELEASED
                and s.is_export
                and not at_least(Track.OPS, s.ops, OpsState.SAILED)
            ):
                missing.append(Requirement.track(Track.OPS, OpsState.SAILED))
        case Track.MONEY:
            missing.extend(_money_requirements(facts, to))
        case Track.REGULATORY:
            missing.extend(_regulatory_requirements(facts, to))
        case _:
            pass
    return tuple(missing)


def _money_requirements(facts: TrackFacts, to: str) -> list[str]:
    s = facts.snapshot
    missing: list[str] = []
    # Exports are receivables the payments module records (its screens are the manual twin);
    # imports are payables nothing records yet, so a person moves them.
    recorded = s.is_export
    invoicing = (MoneyState.INVOICED, MoneyState.PAID, MoneyState.REALISED)
    if recorded and to in invoicing and facts.invoices < 1:
        missing.append(Requirement.INVOICE)
    if recorded and to == MoneyState.PARTLY_PAID and facts.invoices_with_payment < 1:
        missing.append(Requirement.PAYMENT)
    unpaid = facts.invoices > 0 and facts.invoices_paid < facts.invoices
    if recorded and to in (MoneyState.PAID, MoneyState.REALISED) and unpaid:
        missing.append(Requirement.INVOICES_PAID)
    if to == MoneyState.REALISED and not (
        facts.realisations > 0 and facts.realisations_complete >= facts.realisations
    ):
        missing.append(Requirement.REALISATION)
    return missing


def _regulatory_requirements(facts: TrackFacts, to: str) -> list[str]:
    s = facts.snapshot
    if to in (RegulatoryState.NOT_STARTED, RegulatoryState.NOT_APPLICABLE):
        return []
    # Filing needs the documents due before customs (the old docs → customs guard, ADR 0041).
    missing = [Requirement.document(c) for c in facts.pre_shipment_outstanding]
    if to == RegulatoryState.FILED:
        return missing
    clearance = _clearance(s)
    if not facts.done(clearance) and not facts.customs_cleared:
        missing.append(Requirement.milestone(clearance))
    if to == RegulatoryState.CLEARED:
        return missing
    if s.is_export and not at_least(Track.OPS, s.ops, OpsState.SAILED):
        missing.append(Requirement.track(Track.OPS, OpsState.SAILED))
    if to == RegulatoryState.POST_SHIPMENT:
        return missing
    if s.realisation_required and not at_least(Track.MONEY, s.money, MoneyState.REALISED):
        missing.append(Requirement.track(Track.MONEY, MoneyState.REALISED))
    if facts.incentive_claims_open > 0:
        missing.append(Requirement.INCENTIVE_CLAIMS)
    return missing


# ---------------------------------------------------------------- derived moves


def _available(facts: TrackFacts, track: Track) -> tuple[str, ...]:
    """The states `track` can be in for this shipment."""
    if track is Track.MONEY and not facts.snapshot.realisation_required:
        return tuple(st for st in TRACK_STATES[track] if st != MoneyState.REALISED)
    return TRACK_STATES[track]


def supported(facts: TrackFacts, track: Track) -> str:
    """The furthest state the facts prove and whose requirements hold (else the first)."""
    path = [st for st in TRACK_PATHS[track] if st in _available(facts, track)]
    for state in reversed(path[1:]):
        if _proven(facts, track, state) and not requirements(facts, track, state):
            return state
    return path[0]


def _with_state(snapshot: TrackSnapshot, track: Track, state: str) -> TrackSnapshot:
    match track:
        case Track.OPS:
            return dataclasses.replace(snapshot, ops=OpsState(state))
        case Track.DOCUMENTS:
            return dataclasses.replace(snapshot, documents=DocumentsState(state))
        case Track.MONEY:
            return dataclasses.replace(snapshot, money=MoneyState(state))
        case Track.REGULATORY:
            return dataclasses.replace(snapshot, regulatory=RegulatoryState(state))
        case _:
            return dataclasses.replace(snapshot, status=ShipmentStatus(state))


def derive(facts: TrackFacts) -> tuple[TrackMove, ...]:
    """Forward moves the facts justify, across all four tracks (to a fixpoint: one track's move
    can satisfy another's guard). One move per track, from its stored state to its final one."""
    if facts.snapshot.status in (ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED):
        return ()
    start = facts.snapshot
    current = facts
    for _ in range(len(PARALLEL_TRACKS) * 2):
        changed = False
        for track in PARALLEL_TRACKS:
            state = current.snapshot.state(track)
            if track is Track.REGULATORY and state == RegulatoryState.NOT_APPLICABLE:
                continue
            target = supported(current, track)
            if position(track, target) > position(track, state):
                current = current.with_snapshot(_with_state(current.snapshot, track, target))
                changed = True
        if not changed:
            break
    moves: list[TrackMove] = []
    for track in PARALLEL_TRACKS:
        before, after = start.state(track), current.snapshot.state(track)
        if before != after:
            moves.append(
                TrackMove(
                    track,
                    before,
                    after,
                    TrackChangeSource.DERIVED,
                    evidence=_proven(current, track, after),
                )
            )
    return tuple(moves)


# ---------------------------------------------------------------- opening balance (ADR 0113)

INITIAL_STATES: dict[Track, str] = {track: TRACK_PATHS[track][0] for track in PARALLEL_TRACKS}


def opening_conflicts(snapshot: TrackSnapshot) -> tuple[str, ...]:
    """The cross-track rules that don't depend on recorded facts, checked on the states an
    imported shipment starts in (empty: they fit together). Codes as `requirements` returns."""
    s = snapshot
    out: list[str] = []
    cleared = s.regulatory in CLEARED_OR_LATER
    sailed = at_least(Track.OPS, s.ops, OpsState.SAILED)
    if s.is_export and sailed and not cleared:
        out.append(Requirement.track(Track.REGULATORY, RegulatoryState.CLEARED))
    if not s.is_export and s.ops == OpsState.DELIVERED and not cleared:
        out.append(Requirement.track(Track.REGULATORY, RegulatoryState.CLEARED))
    late_regulatory = s.regulatory in (RegulatoryState.POST_SHIPMENT, RegulatoryState.COMPLETE)
    if s.is_export and not sailed and (s.documents == DocumentsState.RELEASED or late_regulatory):
        out.append(Requirement.track(Track.OPS, OpsState.SAILED))
    if (
        s.regulatory == RegulatoryState.COMPLETE
        and s.realisation_required
        and s.money != MoneyState.REALISED
    ):
        out.append(Requirement.track(Track.MONEY, MoneyState.REALISED))
    return tuple(dict.fromkeys(out))


def opening_moves(
    facts: TrackFacts, states: dict[Track, str], reason: str
) -> tuple[TrackMove, ...]:
    """The moves that put a new shipment's tracks where it stood when the workspace started
    (ADR 0113). Raises `TransitionError` when it can't: the shipment isn't open or its tracks
    already moved, a state doesn't exist for this shipment, or the states contradict each other."""
    s = facts.snapshot
    if s.status is not ShipmentStatus.OPEN or any(
        s.state(track) != INITIAL_STATES[track] for track in PARALLEL_TRACKS
    ):
        raise IllegalTransitionError(copy.OPENING_BALANCES["opening_balance_refused"])
    target = s
    for track, state in states.items():
        if track is Track.SHIPMENT or state not in _available(facts, track):
            raise IllegalTransitionError(
                copy.illegal_transition(track.value, s.state(track), state)
            )
        target = _with_state(target, track, state)
    conflicts = opening_conflicts(target)
    if conflicts:
        raise GuardFailedError(
            copy.OPENING_BALANCES["opening_states_conflict"].format(conflicts=", ".join(conflicts)),
            missing=conflicts,
        )
    return tuple(
        TrackMove(
            track, s.state(track), target.state(track), TrackChangeSource.OPENING_BALANCE, reason
        )
        for track in PARALLEL_TRACKS
        if target.state(track) != s.state(track)
    )


def apply_moves(snapshot: TrackSnapshot, moves: Iterable[TrackMove]) -> TrackSnapshot:
    for move in moves:
        snapshot = _with_state(snapshot, move.track, move.to_state)
    return snapshot


# ---------------------------------------------------------------- manual moves


def _clean(reason: str | None) -> str | None:
    if reason is None:
        return None
    stripped = reason.strip()
    return stripped or None


def decide(facts: TrackFacts, track: Track, to: str, reason: str | None = None) -> TrackMove:
    """Plan a person's move or raise `TransitionError` saying why it can't happen."""
    if track is Track.SHIPMENT:
        return _decide_status(facts, to, reason)
    s = facts.snapshot
    current = s.state(track)
    if s.status in (ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED):
        raise IllegalTransitionError(copy.SHIPMENT["closed"])
    if to not in _available(facts, track):
        raise IllegalTransitionError(copy.illegal_transition(track.value, current, to))
    if to == current:
        raise IllegalTransitionError(
            copy.SHIPMENT["same_state"].format(state=copy.track_state_label(track.value, to))
        )
    if s.status is ShipmentStatus.ON_HOLD:
        raise ShipmentOnHoldError(copy.SHIPMENT["on_hold"])
    why = _clean(reason)
    side = RegulatoryState.NOT_APPLICABLE.value
    backward = to in TRACK_PATHS[track] and current in TRACK_PATHS[track]
    backward = backward and position(track, to) < position(track, current)
    if (backward or side in (to, current)) and why is None:
        raise GuardFailedError(
            copy.SHIPMENT["reason_required_track"], missing=(Requirement.REASON,)
        )
    if to == side:
        return TrackMove(track, current, to, TrackChangeSource.MANUAL, why)
    if backward:
        furthest = supported(facts.with_snapshot(_with_state(s, track, to)), track)
        if position(track, furthest) > position(track, to):
            proof = (Requirement.facts(track, furthest),)
            raise GuardFailedError(copy.guard_failed(track.value, to, proof), missing=proof)
        return TrackMove(track, current, to, TrackChangeSource.MANUAL, why)
    missing = requirements(facts, track, to)
    if missing:
        raise GuardFailedError(copy.guard_failed(track.value, to, missing), missing=missing)
    return TrackMove(track, current, to, TrackChangeSource.MANUAL, why)


def _decide_status(facts: TrackFacts, to: str, reason: str | None) -> TrackMove:
    s = facts.snapshot
    current = s.status
    targets: dict[ShipmentStatus, frozenset[ShipmentStatus]] = {
        ShipmentStatus.OPEN: frozenset(
            {ShipmentStatus.ON_HOLD, ShipmentStatus.CANCELLED, ShipmentStatus.CLOSED}
        ),
        ShipmentStatus.ON_HOLD: frozenset({ShipmentStatus.OPEN, ShipmentStatus.CANCELLED}),
        ShipmentStatus.CLOSED: frozenset(),
        ShipmentStatus.CANCELLED: frozenset(),
    }
    if to not in targets[current]:
        raise IllegalTransitionError(
            copy.illegal_transition(Track.SHIPMENT.value, current.value, to)
        )
    target = ShipmentStatus(to)
    why = _clean(reason)
    if target in (ShipmentStatus.ON_HOLD, ShipmentStatus.CANCELLED) and why is None:
        raise GuardFailedError(copy.SHIPMENT["reason_required"], missing=(Requirement.REASON,))
    if target is ShipmentStatus.CLOSED:
        missing = tuple(Requirement.complete(t) for t, done in completion(s).items() if not done)
        if missing:
            # Say what is still owed after shipment, not only which tracks are behind (ADR 0105).
            missing = (*missing, *(o for o in obligations(facts) if o not in missing))
            raise GuardFailedError(
                copy.guard_failed(Track.SHIPMENT.value, to, missing), missing=missing
            )
    return TrackMove(Track.SHIPMENT, current.value, to, TrackChangeSource.MANUAL, why)


def obligations(facts: TrackFacts) -> tuple[str, ...]:
    """Post-shipment obligations still open, from the recorded facts (ADR 0105): invoices not
    settled, no realisation recorded, a realisation waiting for its certificate, an incentive
    claim not credited or closed. Realisation counts only where the pack realises proceeds."""
    s = facts.snapshot
    out: list[str] = []
    if s.is_export and facts.invoices > 0 and facts.invoices_paid < facts.invoices:
        out.append(Requirement.INVOICES_PAID)
    if s.realisation_required:
        if facts.realisations == 0:
            out.append(Requirement.REALISATION)
        elif facts.realisations_complete < facts.realisations:
            out.append(Requirement.REALISATION_CERTIFICATE)
    if facts.incentive_claims_open > 0:
        out.append(Requirement.INCENTIVE_CLAIMS)
    return tuple(out)


def options(facts: TrackFacts) -> tuple[TransitionOption, ...]:
    """Every move the change-status dialog can offer, with what each still needs."""
    s = facts.snapshot
    if s.status in (ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED):
        return ()
    out: list[TransitionOption] = []
    for track in (*PARALLEL_TRACKS, Track.SHIPMENT):
        current = s.state(track)
        for to in _available(facts, track):
            if to == current:
                continue
            try:
                decide(facts, track, to, "x")
                missing: tuple[str, ...] = ()
            except ShipmentOnHoldError:
                continue
            except IllegalTransitionError:
                continue
            except GuardFailedError as exc:
                missing = exc.missing
            needs_reason = _needs_reason(facts, track, to)
            path = TRACK_PATHS[track]
            backward = (
                track is not Track.SHIPMENT
                and to in path
                and current in path
                and position(track, to) < position(track, current)
            )
            out.append(TransitionOption(track, to, backward, needs_reason, missing))
    return tuple(out)


def _needs_reason(facts: TrackFacts, track: Track, to: str) -> bool:
    if track is Track.SHIPMENT:
        return to in (ShipmentStatus.ON_HOLD, ShipmentStatus.CANCELLED)
    current = facts.snapshot.state(track)
    side = RegulatoryState.NOT_APPLICABLE.value
    if side in (to, current):
        return True
    path = TRACK_PATHS[track]
    return to in path and current in path and position(track, to) < position(track, current)
