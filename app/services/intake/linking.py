"""Link a conversation to a shipment or sales order by scoring candidates (BUILD_PROMPT §8.1 step 4,
ADR 0050). Pure: the repository gathers candidates with the evidence each matched; this module
scores and decides.

Evidence and its weight (independent signals combine as 1 - Π(1 - w)):

| Signal | Weight |
|---|---|
| our own reference (EXP-0418, SO/PI/QT numbers) | 0.90 |
| container / booking / bill of lading number | 0.85 |
| customer PO number | 0.80 |
| invoice number | 0.70 |
| the candidate's customer is the sender's party | 0.15 |
| a catalogue product named in the message is on the candidate | 0.10 (once) |
| the candidate is active (not closed or cancelled) | 0.05 |

Penalties multiply the result: candidate belongs to another party than the sender's (x0.5), the
candidate is closed or cancelled (x0.6). Auto-link needs score >= `AUTO_LINK_THRESHOLD` and a lead
of `MIN_MARGIN` over the runner-up; otherwise the thread "needs linking" with ranked candidates.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

from app.core.integration_constants import ReferenceKind
from app.core.intake_constants import LinkDecision, LinkTargetType

AUTO_LINK_THRESHOLD = 0.80
MIN_MARGIN = 0.15
MAX_CANDIDATES = 5


class LinkSignal(StrEnum):
    INTERNAL_REFERENCE = "internal_reference"
    CONTAINER = "container"
    BOOKING = "booking"
    BILL_OF_LADING = "bill_of_lading"
    PURCHASE_ORDER = "purchase_order"
    INVOICE = "invoice"
    SAME_PARTY = "same_party"
    OTHER_PARTY = "other_party"
    PRODUCT = "product"
    ACTIVE = "active"
    CLOSED = "closed"


REFERENCE_SIGNAL: Mapping[ReferenceKind, LinkSignal] = {
    ReferenceKind.INTERNAL: LinkSignal.INTERNAL_REFERENCE,
    ReferenceKind.CONTAINER: LinkSignal.CONTAINER,
    ReferenceKind.BOOKING: LinkSignal.BOOKING,
    ReferenceKind.BILL_OF_LADING: LinkSignal.BILL_OF_LADING,
    ReferenceKind.PURCHASE_ORDER: LinkSignal.PURCHASE_ORDER,
    ReferenceKind.INVOICE: LinkSignal.INVOICE,
}
WEIGHTS: Mapping[LinkSignal, float] = {
    LinkSignal.INTERNAL_REFERENCE: 0.90,
    LinkSignal.CONTAINER: 0.85,
    LinkSignal.BOOKING: 0.85,
    LinkSignal.BILL_OF_LADING: 0.85,
    LinkSignal.PURCHASE_ORDER: 0.80,
    LinkSignal.INVOICE: 0.70,
    LinkSignal.SAME_PARTY: 0.15,
    LinkSignal.PRODUCT: 0.10,
    LinkSignal.ACTIVE: 0.05,
}
PENALTIES: Mapping[LinkSignal, float] = {LinkSignal.OTHER_PARTY: 0.5, LinkSignal.CLOSED: 0.6}


@dataclass(frozen=True, slots=True)
class MatchedRef:
    kind: ReferenceKind
    value: str


@dataclass(frozen=True, slots=True)
class LinkCandidate:
    """One shipment or sales order and the evidence the repository found for it."""

    target_type: LinkTargetType
    target_id: uuid.UUID
    label: str  # its human reference (EXP-0418, SO-26-0031)
    party_id: uuid.UUID | None
    active: bool
    matched_refs: tuple[MatchedRef, ...] = ()
    product_hits: int = 0
    sales_order_id: uuid.UUID | None = None  # a shipment's sales order


@dataclass(frozen=True, slots=True)
class ScoredCandidate:
    target_type: LinkTargetType
    target_id: uuid.UUID
    label: str
    score: float
    signals: tuple[LinkSignal, ...]
    matched_refs: tuple[MatchedRef, ...] = ()


@dataclass(frozen=True, slots=True)
class LinkResult:
    decision: LinkDecision
    chosen: ScoredCandidate | None
    ranked: tuple[ScoredCandidate, ...] = field(default_factory=tuple)


def score_candidate(c: LinkCandidate, sender_party_id: uuid.UUID | None) -> ScoredCandidate:
    signals: list[LinkSignal] = []
    for ref in c.matched_refs:
        sig = REFERENCE_SIGNAL[ref.kind]
        if sig not in signals:
            signals.append(sig)
    if sender_party_id is not None and c.party_id is not None:
        signals.append(
            LinkSignal.SAME_PARTY if c.party_id == sender_party_id else LinkSignal.OTHER_PARTY
        )
    if c.product_hits > 0:
        signals.append(LinkSignal.PRODUCT)
    signals.append(LinkSignal.ACTIVE if c.active else LinkSignal.CLOSED)
    miss = 1.0
    for sig in signals:
        miss *= 1.0 - WEIGHTS.get(sig, 0.0)
    score = 1.0 - miss
    for sig in signals:
        score *= PENALTIES.get(sig, 1.0)
    return ScoredCandidate(
        target_type=c.target_type,
        target_id=c.target_id,
        label=c.label,
        score=round(min(max(score, 0.0), 1.0), 4),
        signals=tuple(signals),
        matched_refs=c.matched_refs,
    )


def roll_up(candidates: Iterable[LinkCandidate]) -> list[LinkCandidate]:
    """A sales order with exactly one shipment among the candidates hands its evidence to that
    shipment (the shipment is the more specific link) and drops out; with several shipments it
    stays, because its references can't tell them apart."""
    items = list(candidates)
    orders = {c.target_id: c for c in items if c.target_type is LinkTargetType.SALES_ORDER}
    shipments_of: dict[uuid.UUID, list[LinkCandidate]] = {}
    for c in items:
        if c.target_type is LinkTargetType.SHIPMENT and c.sales_order_id is not None:
            if c.sales_order_id in orders:
                shipments_of.setdefault(c.sales_order_id, []).append(c)
    out: list[LinkCandidate] = []
    absorbed: set[uuid.UUID] = set()
    for order_id, ships in shipments_of.items():
        if len(ships) == 1:
            absorbed.add(order_id)
    for c in items:
        if c.target_type is LinkTargetType.SALES_ORDER and c.target_id in absorbed:
            continue
        so_id = c.sales_order_id
        if c.target_type is LinkTargetType.SHIPMENT and so_id is not None and so_id in absorbed:
            order = orders[so_id]
            refs = tuple(dict.fromkeys((*c.matched_refs, *order.matched_refs)))
            out.append(
                replace(c, matched_refs=refs, product_hits=max(c.product_hits, order.product_hits))
            )
        else:
            out.append(c)
    return out


def decide_link(
    candidates: Sequence[LinkCandidate],
    sender_party_id: uuid.UUID | None,
    *,
    held: bool = False,
    already_linked: bool = False,
    threshold: float = AUTO_LINK_THRESHOLD,
    margin: float = MIN_MARGIN,
) -> LinkResult:
    ranked = sorted(
        (score_candidate(c, sender_party_id) for c in roll_up(candidates)),
        key=lambda s: (-s.score, s.label, str(s.target_id)),
    )[:MAX_CANDIDATES]
    if already_linked:
        return LinkResult(LinkDecision.ALREADY_LINKED, None, tuple(ranked))
    if held:
        return LinkResult(LinkDecision.NOT_LINKED_HELD, None, tuple(ranked))
    if ranked and ranked[0].score >= threshold:
        runner_up = ranked[1].score if len(ranked) > 1 else 0.0
        if ranked[0].score - runner_up >= margin:
            return LinkResult(LinkDecision.AUTO_LINKED, ranked[0], tuple(ranked))
    return LinkResult(LinkDecision.NEEDS_LINKING, None, tuple(ranked))
