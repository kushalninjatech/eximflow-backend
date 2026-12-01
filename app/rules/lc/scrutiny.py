"""LC scrutiny (ADR 0099 §4; LC-03c): the clauses a person reviews, with deterministic flags.

Clauses are the MT700 header tags the LC carries and one per 46A document and 47A condition.
Each has a stable key (`32B`, `46A.2`) and the text a decision is made on: when the text changes
(an edit, an accepted amendment) an earlier decision is stale. Pure: no I/O, `today` is passed in.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.rules_constants import ShipmentTerm
from app.rules.lc.terms import UCP_DEFAULT_PRESENTATION_DAYS


@dataclass(frozen=True)
class ClauseSource:
    """A 46A document or 47A condition as parsed (ADR 0034)."""

    position: int
    raw_clause: str
    is_risky: bool = False


@dataclass(frozen=True)
class ScrutinyTerms:
    lc_number: str
    currency: str
    amount: Decimal
    expiry_date: date
    tolerance_plus_pct: Decimal = Decimal(0)
    tolerance_minus_pct: Decimal = Decimal(0)
    additional_amounts: str | None = None
    expiry_place: str | None = None
    applicable_rules: str | None = None
    available_with_by: str | None = None
    draft_terms: str | None = None
    partial_shipments: ShipmentTerm | None = None
    partial_shipments_text: str | None = None
    transhipment: ShipmentTerm | None = None
    transhipment_text: str | None = None
    place_of_receipt: str | None = None
    port_of_loading: str | None = None
    port_of_discharge: str | None = None
    final_destination: str | None = None
    latest_shipment_date: date | None = None
    shipment_period: str | None = None
    goods_description: str | None = None
    presentation_days: int = UCP_DEFAULT_PRESENTATION_DAYS
    presentation_text: str | None = None
    confirmation: str | None = None
    charges: str | None = None
    documents: tuple[ClauseSource, ...] = ()
    conditions: tuple[ClauseSource, ...] = ()


@dataclass(frozen=True)
class Clause:
    key: str
    tag: str
    label: str
    text: str
    flags: tuple[str, ...] = field(default_factory=tuple)


def _term(value: ShipmentTerm | None, text: str | None) -> str | None:
    if value is None and not text:
        return None
    return " — ".join(p for p in (value.value if value else None, text) if p)


def _days(on: date | None) -> str | None:
    return on.isoformat() if on else None


type _Text = Callable[[ScrutinyTerms], str | None]

# (tag, label, text). Only tags the LC carries become clauses (32B and 31D always do).
HEADER: tuple[tuple[str, str, _Text], ...] = (
    ("32B", "Currency and amount", lambda t: f"{t.currency} {t.amount:f}"),
    (
        "39A",
        "Amount tolerance",
        lambda t: (
            f"+{t.tolerance_plus_pct:f}% / -{t.tolerance_minus_pct:f}%"
            if t.tolerance_plus_pct or t.tolerance_minus_pct
            else None
        ),
    ),
    ("39C", "Additional amounts", lambda t: t.additional_amounts),
    (
        "31D",
        "Expiry date and place",
        lambda t: " ".join(p for p in (t.expiry_date.isoformat(), t.expiry_place) if p),
    ),
    ("40E", "Applicable rules", lambda t: t.applicable_rules),
    ("41A", "Available with / by", lambda t: t.available_with_by),
    ("42C", "Drafts at", lambda t: t.draft_terms),
    ("43P", "Partial shipments", lambda t: _term(t.partial_shipments, t.partial_shipments_text)),
    ("43T", "Transhipment", lambda t: _term(t.transhipment, t.transhipment_text)),
    ("44A", "Place of receipt", lambda t: t.place_of_receipt),
    ("44E", "Port of loading", lambda t: t.port_of_loading),
    ("44F", "Port of discharge", lambda t: t.port_of_discharge),
    ("44B", "Final destination", lambda t: t.final_destination),
    ("44C", "Latest shipment date", lambda t: _days(t.latest_shipment_date)),
    ("44D", "Shipment period", lambda t: t.shipment_period),
    ("45A", "Description of goods", lambda t: t.goods_description),
    (
        "48",
        "Presentation period",
        lambda t: t.presentation_text or f"{t.presentation_days} days after shipment",
    ),
    ("49", "Confirmation", lambda t: t.confirmation),
    ("71D", "Charges", lambda t: t.charges),
)


def clauses(terms: ScrutinyTerms, *, today: date) -> list[Clause]:
    out: list[Clause] = []
    for tag, label, text_of in HEADER:
        text = text_of(terms)
        if text:
            out.append(Clause(tag, tag, label, text, _header_flags(tag, terms, today)))
    for doc in terms.documents:
        flags = ("soft_clause",) if doc.is_risky else ()
        out.append(
            Clause(f"46A.{doc.position}", "46A", f"Document {doc.position}", doc.raw_clause, flags)
        )
    for cond in terms.conditions:
        flags = ("soft_clause",) if cond.is_risky else ()
        out.append(
            Clause(
                f"47A.{cond.position}", "47A", f"Condition {cond.position}", cond.raw_clause, flags
            )
        )
    return out


def _header_flags(tag: str, t: ScrutinyTerms, today: date) -> tuple[str, ...]:
    flags: list[str] = []
    match tag:
        case "31D":
            if t.expiry_date < today:
                flags.append("expiry_passed")
        case "44C":
            if t.latest_shipment_date is not None:
                if t.latest_shipment_date < today:
                    flags.append("latest_shipment_passed")
                window = (t.expiry_date - t.latest_shipment_date).days
                if window < t.presentation_days:
                    flags.append("presentation_window_short")
        case "48":
            if t.presentation_days < UCP_DEFAULT_PRESENTATION_DAYS:
                flags.append("presentation_period_short")
        case "43T":
            if t.transhipment is ShipmentTerm.NOT_ALLOWED:
                flags.append("transhipment_prohibited")
        case _:
            pass
    return tuple(flags)


@dataclass(frozen=True)
class Decision:
    decision: str
    clause_text: str


def is_stale(clause: Clause, decision: Decision | None) -> bool:
    return decision is not None and decision.clause_text != clause.text
