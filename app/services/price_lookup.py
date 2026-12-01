"""Which price list prices a product for a buyer, on a date, for a quantity (ADR 0083), pure.

Every line for the product on a live (not archived) list is a candidate. A candidate is eligible
when, in this order (the first failure is its outcome):

1. its list is active;
2. the list is valid on the date (`valid_from`/`valid_to` inclusive, open ends allowed);
3. the list covers the buyer: the buyer is named on it (scope `buyer`), or the buyer's country is
   (scope `country`), or it names neither (scope `general`). Without a buyer only general lists
   apply;
4. currency and Incoterm match when the caller asks for one;
5. the line is for the asked packing, or for no packing;
6. the asked unit converts to the line's unit (product conversions and SI factors);
7. the quantity reaches the line's MOQ.

The eligible candidate with the highest key wins, compared left to right:
`(scope rank, packing exact, unit exact, list valid_from, list created_at, list id)`: a buyer list
beats a country list beats a general one; a line for exactly the asked packing (or, when none is
asked, a line without packing) beats a generic one; a line in the asked unit beats a converted
one; then the list that started most recently, then the newest list, then the id (UUIDv7, so
still the newest) so the answer never depends on row order. Price never breaks a tie: the most
specific, most recent agreement applies even when an older one was cheaper.

The price is the line's break with the largest `min_quantity` not above the quantity, else the
line's base price (no quantity: the base price). It is per the line's unit; the per-asked-unit
price is also given.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.core.pricing_constants import SCOPE_RANK, CandidateOutcome, PriceListStatus, PriceScope

PRICE_PLACES = Decimal("0.0001")

type Convert = Callable[[Decimal, str, str], Decimal | None]


@dataclass(frozen=True, slots=True)
class ListFacts:
    id: uuid.UUID
    ref: str
    name: str
    status: str
    currency: str
    incoterm: str | None
    incoterm_place: str | None
    valid_from: date | None
    valid_to: date | None
    buyer_ids: frozenset[uuid.UUID]
    countries: frozenset[str]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class LineFacts:
    id: uuid.UUID
    price_list_id: uuid.UUID
    packing_id: uuid.UUID | None
    unit: str
    moq: Decimal | None
    unit_price: Decimal
    # (min_quantity, unit_price), any order.
    breaks: tuple[tuple[Decimal, Decimal], ...] = ()


@dataclass(frozen=True, slots=True)
class LookupQuery:
    on: date
    unit: str
    quantity: Decimal | None = None
    buyer_id: uuid.UUID | None = None
    buyer_country: str | None = None
    packing_id: uuid.UUID | None = None
    currency: str | None = None
    incoterm: str | None = None


@dataclass(frozen=True, slots=True)
class Candidate:
    list: ListFacts
    line: LineFacts
    outcome: CandidateOutcome
    scope: PriceScope | None = None
    quantity_in_line_unit: Decimal | None = None
    unit_price: Decimal | None = None
    break_min_quantity: Decimal | None = None
    # Price per the asked unit (None when the units are the same or not convertible).
    unit_price_per_asked_unit: Decimal | None = None


@dataclass(frozen=True, slots=True)
class LookupResult:
    match: Candidate | None
    candidates: tuple[Candidate, ...]


def scope_for(facts: ListFacts, query: LookupQuery) -> PriceScope | None:
    if query.buyer_id is not None and query.buyer_id in facts.buyer_ids:
        return PriceScope.BUYER
    if query.buyer_country is not None and query.buyer_country in facts.countries:
        return PriceScope.COUNTRY
    if not facts.buyer_ids and not facts.countries:
        return PriceScope.GENERAL
    return None


def price_for(line: LineFacts, quantity: Decimal | None) -> tuple[Decimal, Decimal | None]:
    """(unit price, the break's min quantity or None for the base price)."""
    if quantity is None:
        return line.unit_price, None
    reached = [b for b in line.breaks if b[0] <= quantity]
    if not reached:
        return line.unit_price, None
    min_quantity, price = max(reached, key=lambda b: b[0])
    return price, min_quantity


def _covers(facts: ListFacts, on: date) -> bool:
    return (facts.valid_from is None or facts.valid_from <= on) and (
        facts.valid_to is None or on <= facts.valid_to
    )


def _assess(facts: ListFacts, line: LineFacts, query: LookupQuery, convert: Convert) -> Candidate:
    def refuse(outcome: CandidateOutcome, scope: PriceScope | None = None) -> Candidate:
        return Candidate(facts, line, outcome, scope)

    if facts.status != PriceListStatus.ACTIVE:
        return refuse(CandidateOutcome.NOT_ACTIVE)
    if not _covers(facts, query.on):
        return refuse(CandidateOutcome.NOT_VALID_ON_DATE)
    scope = scope_for(facts, query)
    if scope is None:
        return refuse(CandidateOutcome.BUYER_NOT_COVERED)
    if query.currency is not None and facts.currency != query.currency:
        return refuse(CandidateOutcome.CURRENCY_MISMATCH, scope)
    if query.incoterm is not None and facts.incoterm != query.incoterm:
        return refuse(CandidateOutcome.INCOTERM_MISMATCH, scope)
    if query.packing_id is not None and line.packing_id not in (None, query.packing_id):
        return refuse(CandidateOutcome.PACKING_MISMATCH, scope)
    per_asked = convert(Decimal(1), query.unit, line.unit)
    if per_asked is None:
        return refuse(CandidateOutcome.UNIT_NOT_CONVERTIBLE, scope)
    quantity = None if query.quantity is None else convert(query.quantity, query.unit, line.unit)
    if quantity is not None and line.moq is not None and quantity < line.moq:
        return Candidate(facts, line, CandidateOutcome.BELOW_MOQ, scope, quantity)
    price, min_quantity = price_for(line, quantity)
    asked = None
    if line.unit != query.unit:
        asked = (price * per_asked).quantize(PRICE_PLACES, rounding=ROUND_HALF_UP)
    return Candidate(
        facts,
        line,
        CandidateOutcome.MATCHED,
        scope,
        quantity,
        price,
        min_quantity,
        asked,
    )


def _rank_key(c: Candidate, query: LookupQuery) -> tuple[int, int, int, date, datetime, str]:
    packing_exact = int(c.line.packing_id == query.packing_id)
    unit_exact = int(c.line.unit == query.unit)
    return (
        SCOPE_RANK[c.scope] if c.scope is not None else 0,
        packing_exact,
        unit_exact,
        c.list.valid_from or date.min,
        c.list.created_at,
        str(c.list.id),
    )


_OUTCOME_ORDER = {o: n for n, o in enumerate(CandidateOutcome)}


def evaluate(
    query: LookupQuery,
    lists: Sequence[ListFacts],
    lines: Sequence[LineFacts],
    convert: Convert,
) -> LookupResult:
    by_id = {f.id: f for f in lists}
    assessed = [
        _assess(by_id[line.price_list_id], line, query, convert)
        for line in lines
        if line.price_list_id in by_id
    ]
    eligible = sorted(
        (c for c in assessed if c.outcome is CandidateOutcome.MATCHED),
        key=lambda c: _rank_key(c, query),
        reverse=True,
    )
    if not eligible:
        refused = sorted(assessed, key=lambda c: (_OUTCOME_ORDER[c.outcome], c.list.ref))
        return LookupResult(None, tuple(refused))
    best, *rest = eligible
    outranked = [
        Candidate(
            c.list,
            c.line,
            CandidateOutcome.OUTRANKED,
            c.scope,
            c.quantity_in_line_unit,
            c.unit_price,
            c.break_min_quantity,
            c.unit_price_per_asked_unit,
        )
        for c in rest
    ]
    refused = sorted(
        (c for c in assessed if c.outcome is not CandidateOutcome.MATCHED),
        key=lambda c: (_OUTCOME_ORDER[c.outcome], c.list.ref),
    )
    return LookupResult(best, (best, *outranked, *refused))
