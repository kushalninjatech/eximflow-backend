"""Freight quotes to landed cost, and the recommendation between them (ADR 0057). Pure, Decimal.

Landed freight cost = ocean freight + surcharges (BAF, CAF, PSS ...) + origin local charges +
destination local charges. Per-container charges are multiplied by the container count, per-BL and
per-shipment charges counted once. Each line amount is rounded once to its currency's minor unit
(ADR 0023) and totals are exact sums of line amounts. A quote whose lines use several currencies has
no single landed cost: no exchange rate is ever assumed.

Free days at destination have a value: each extra free day saves the per-diem (demurrage/detention
per container per day) that would otherwise be paid. When comparing, the quote with the fewest
free days is the baseline; `adjusted = landed - (free days - baseline) x per diem x containers`.
The per diem is the quote's own (same currency) or the one the caller assumes; without either,
free days are reported but not valued.

Recommendation: the lowest adjusted cost ("best value"); ties go to the faster, then the cheaper
quote, then the older one. Expired quotes, AI-read quotes nobody checked, quotes without ocean
freight or a single-currency total, and quotes in a currency other than the comparison's are
listed with the reason they were left out.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.tracking_constants import (
    ChargeBasis,
    ChargeCode,
    ChargeSide,
    QuoteExclusion,
    RecommendationTag,
)
from app.services.pricing import round_money

ZERO = Decimal(0)


@dataclass(frozen=True)
class ChargeInput:
    code: ChargeCode
    side: ChargeSide
    basis: ChargeBasis
    unit_amount: Decimal
    currency: str


@dataclass(frozen=True)
class PricedCharge:
    charge: ChargeInput
    quantity: int
    amount: Decimal


@dataclass(frozen=True)
class LandedCost:
    lines: tuple[PricedCharge, ...]
    # side -> currency -> amount
    by_side: dict[ChargeSide, dict[str, Decimal]]
    totals: dict[str, Decimal]
    issues: tuple[QuoteExclusion, ...] = ()

    @property
    def currency(self) -> str | None:
        return next(iter(self.totals)) if len(self.totals) == 1 else None

    @property
    def total(self) -> Decimal | None:
        return self.totals[self.currency] if self.currency is not None else None


def charge_quantity(basis: ChargeBasis, container_count: int) -> int:
    if container_count < 1:
        raise ValueError("container_count must be at least 1")
    return container_count if basis is ChargeBasis.PER_CONTAINER else 1


def price_charge(charge: ChargeInput, container_count: int) -> PricedCharge:
    if not isinstance(charge.unit_amount, Decimal):
        raise TypeError("money must be Decimal")
    if charge.unit_amount < ZERO:
        raise ValueError("charges can't be negative")
    qty = charge_quantity(charge.basis, container_count)
    return PricedCharge(charge, qty, round_money(charge.unit_amount * qty, charge.currency))


def landed_cost(charges: Sequence[ChargeInput], container_count: int) -> LandedCost:
    lines = tuple(price_charge(c, container_count) for c in charges)
    by_side: dict[ChargeSide, dict[str, Decimal]] = {}
    totals: dict[str, Decimal] = {}
    for line in lines:
        side = by_side.setdefault(line.charge.side, {})
        side[line.charge.currency] = side.get(line.charge.currency, ZERO) + line.amount
        totals[line.charge.currency] = totals.get(line.charge.currency, ZERO) + line.amount
    issues: list[QuoteExclusion] = []
    if not any(c.code is ChargeCode.OCEAN for c in charges):
        issues.append(QuoteExclusion.NO_OCEAN_FREIGHT)
    if len(totals) > 1:
        issues.append(QuoteExclusion.MIXED_CURRENCY)
    if not totals:
        issues.append(QuoteExclusion.NO_TOTAL)
    return LandedCost(lines, by_side, totals, tuple(issues))


@dataclass(frozen=True)
class QuoteFacts:
    id: uuid.UUID
    container_count: int
    charges: tuple[ChargeInput, ...]
    transit_days: int | None = None
    free_days_destination: int | None = None
    per_diem_amount: Decimal | None = None
    per_diem_currency: str | None = None
    valid_until: date | None = None
    needs_review: bool = False


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str


@dataclass(frozen=True)
class QuoteScore:
    quote_id: uuid.UUID
    landed: LandedCost
    excluded: QuoteExclusion | None = None
    free_days_value: Decimal | None = None
    adjusted: Decimal | None = None
    tags: tuple[RecommendationTag, ...] = ()


@dataclass(frozen=True)
class Comparison:
    currency: str | None
    baseline_free_days: int | None
    scores: tuple[QuoteScore, ...]
    recommended: uuid.UUID | None
    per_diem_assumed: Money | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    def score(self, quote_id: uuid.UUID) -> QuoteScore:
        return next(s for s in self.scores if s.quote_id == quote_id)


def _exclusion(q: QuoteFacts, cost: LandedCost, today: date) -> QuoteExclusion | None:
    if q.valid_until is not None and q.valid_until < today:
        return QuoteExclusion.EXPIRED
    if q.needs_review:
        return QuoteExclusion.NEEDS_REVIEW
    for issue in (
        QuoteExclusion.NO_OCEAN_FREIGHT,
        QuoteExclusion.MIXED_CURRENCY,
        QuoteExclusion.NO_TOTAL,
    ):
        if issue in cost.issues:
            return issue
    return None


def compare_quotes(
    quotes: Sequence[QuoteFacts], *, today: date, assumed_per_diem: Money | None = None
) -> Comparison:
    costs = {q.id: landed_cost(q.charges, q.container_count) for q in quotes}
    excluded = {q.id: _exclusion(q, costs[q.id], today) for q in quotes}
    eligible = [q for q in quotes if excluded[q.id] is None]

    currencies = Counter(costs[q.id].currency for q in eligible)
    target: str | None = None
    if currencies:
        # The currency most eligible quotes use; ties alphabetically (deterministic).
        target = sorted(currencies.items(), key=lambda kv: (-kv[1], kv[0] or ""))[0][0]
    for q in eligible:
        if costs[q.id].currency != target:
            excluded[q.id] = QuoteExclusion.OTHER_CURRENCY
    eligible = [q for q in eligible if excluded[q.id] is None]

    baseline = min((q.free_days_destination or 0 for q in eligible), default=None)
    values: dict[uuid.UUID, Decimal | None] = {}
    adjusted: dict[uuid.UUID, Decimal] = {}
    for q in eligible:
        total = costs[q.id].total
        assert total is not None
        assert baseline is not None
        rate: Decimal | None = None
        if q.per_diem_amount is not None and q.per_diem_currency == target:
            rate = q.per_diem_amount
        elif assumed_per_diem is not None and assumed_per_diem.currency == target:
            rate = assumed_per_diem.amount
        extra = (q.free_days_destination or 0) - baseline
        value = rate * extra * q.container_count if rate is not None else None
        values[q.id] = value
        adjusted[q.id] = total - (value or ZERO)

    tags: dict[uuid.UUID, list[RecommendationTag]] = {q.id: [] for q in quotes}
    order = {q.id: i for i, q in enumerate(quotes)}
    if eligible:

        def landed_of(q: QuoteFacts) -> Decimal:
            total = costs[q.id].total
            assert total is not None
            return total

        cheapest = min(eligible, key=lambda q: (landed_of(q), order[q.id]))
        tags[cheapest.id].append(RecommendationTag.CHEAPEST)
        timed = [q for q in eligible if q.transit_days is not None]
        if timed:
            fastest = min(timed, key=lambda q: (q.transit_days or 0, landed_of(q), order[q.id]))
            tags[fastest.id].append(RecommendationTag.FASTEST)
        with_free = [q for q in eligible if q.free_days_destination is not None]
        if with_free:
            most = max(
                with_free,
                key=lambda q: (q.free_days_destination or 0, -landed_of(q), -order[q.id]),
            )
            tags[most.id].append(RecommendationTag.MOST_FREE_DAYS)
        best = min(
            eligible,
            key=lambda q: (
                adjusted[q.id],
                q.transit_days if q.transit_days is not None else 10_000,
                landed_of(q),
                order[q.id],
            ),
        )
        tags[best.id].append(RecommendationTag.BEST_VALUE)
        recommended: uuid.UUID | None = best.id
    else:
        recommended = None

    scores = tuple(
        QuoteScore(
            quote_id=q.id,
            landed=costs[q.id],
            excluded=excluded[q.id],
            free_days_value=values.get(q.id),
            adjusted=adjusted.get(q.id),
            tags=tuple(tags[q.id]),
        )
        for q in quotes
    )
    return Comparison(
        currency=target,
        baseline_free_days=baseline,
        scores=scores,
        recommended=recommended,
        per_diem_assumed=assumed_per_diem,
    )
