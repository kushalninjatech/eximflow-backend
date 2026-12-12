"""Whether each line of an order or shipment may go ahead under the seller's export-control
regimes (#116, ADR 0284). Pure: the decision service loads the facts, this decides.

For every line and every regime the seller entity's pack declares in force:

- no product, or no classification under the regime: `needs_classification`;
- a listed product (a code on the list) needs a person's decision for the line: no licence needed
  with the reason (`ok`), or a licence that is valid today, held by the seller entity under that
  regime, names the destination, the buyer as end user (an individual licence always names its
  end users; a global or general one only when it lists any) and the item (its code or product;
  a general licence that lists none covers any), with enough value and quantity left for every
  line of the order that uses it (`licence_insufficient` otherwise);
- a product not on the list (EAR99) needs the catch-all answers (military end use, WMD concern,
  sanctioned end user): missing ones are `needs_decision`, any "yes" is `catch_all_flagged` until
  an owner-level override; a licence the person says it needs anyway is checked as above.

A decision holds for the product and code it was made for: once the line's product or the
product's classification changes, the line needs a new one. A classified shipment line that came
from no sales-order line has nowhere to hold a decision: `needs_order_line` (link it to the order
line it delivers, then decide on the order). Nothing is ever decided here.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

from app.core.export_control_constants import LicenceKind
from app.packs.facts import ExportControlRegime, TaxTreatment
from app.packs.registry import get_pack
from app.services.fx_convert import Converter
from app.services.payments.matching import FxRate
from app.validators.units import IncompatibleUnitsError, convert


class CheckStatus(StrEnum):
    OK = "ok"
    NEEDS_CLASSIFICATION = "needs_classification"
    NEEDS_DECISION = "needs_decision"
    LICENCE_INSUFFICIENT = "licence_insufficient"
    CATCH_ALL_FLAGGED = "catch_all_flagged"
    # A shipment line that came from no sales-order line: decisions are made per sales-order line,
    # so the line has to be linked to one (PATCH the shipment line's `sales_order_line_id`) and
    # decided there. Never on an order's own lines.
    NEEDS_ORDER_LINE = "needs_order_line"


# The catch-all questions for a product not on the list, in the order a screen asks them.
CATCH_ALL_KEYS: Final = ("military_end_use", "wmd_concern", "sanctioned_end_user")


# ---------------------------------------------------------------- the seller's packs


def seller_regimes(country: str | None, on: date) -> tuple[ExportControlRegime, ...]:
    """The regimes the seller entity's pack declares in force on `on` (none: nothing to check)."""
    if not country:
        return ()
    return tuple(r for r in get_pack(country).export_control_regimes if r.in_force(on))


def legend_treatment(
    country: str | None, regime: ExportControlRegime, on: date
) -> TaxTreatment | None:
    """The export-control treatment whose legend the regime's controlled lines print (the US
    Destination Control Statement): in force on `on`, else its latest wording."""
    if not country or regime.legend_treatment is None:
        return None
    pack = get_pack(country)
    return pack.tax_treatment(regime.legend_treatment, on) or pack.tax_treatment(
        regime.legend_treatment
    )


# ---------------------------------------------------------------- facts


@dataclass(frozen=True, slots=True)
class ClassFact:
    code: str | None
    not_listed: bool


@dataclass(frozen=True, slots=True)
class DecisionFact:
    product_id: uuid.UUID
    code: str | None
    licence_required: bool
    licence_id: uuid.UUID | None
    reason: str | None
    catch_all: Mapping[str, Any] | None
    overridden: bool


@dataclass(frozen=True, slots=True)
class LicenceFact:
    id: uuid.UUID
    regime: str
    entity_id: uuid.UUID
    kind: str
    # Valid today, not archived (dates and balance; the balance is checked per order below).
    valid: bool
    countries: frozenset[str]
    end_users_named: bool
    end_user_ids: frozenset[uuid.UUID]
    items_named: bool
    item_codes: frozenset[str]
    item_products: frozenset[uuid.UUID]
    currency: str | None
    value_balance: Decimal | None  # None: no value cap
    quantity_unit: str | None
    quantity_balance: Decimal | None  # None: no quantity cap


@dataclass(frozen=True, slots=True)
class LineFact:
    """One line to check. `decision_line_id` is the sales-order line its decisions belong to (None
    for a shipment line that came from no order); `line_id` is what a problem names."""

    line_id: uuid.UUID
    decision_line_id: uuid.UUID | None
    line_no: int
    product_id: uuid.UUID | None
    quantity: Decimal
    unit: str
    value: Decimal | None
    currency: str | None


@dataclass(frozen=True, slots=True)
class CheckFacts:
    entity_id: uuid.UUID
    destination: str | None
    end_user_id: uuid.UUID | None
    regimes: tuple[str, ...]
    lines: tuple[LineFact, ...]
    classifications: Mapping[tuple[uuid.UUID, str], ClassFact] = field(default_factory=dict)
    decisions: Mapping[tuple[uuid.UUID, str], DecisionFact] = field(default_factory=dict)
    licences: Mapping[uuid.UUID, LicenceFact] = field(default_factory=dict)
    rates: tuple[FxRate, ...] = ()
    on: date = date.min


@dataclass(frozen=True, slots=True)
class LineResult:
    line_id: uuid.UUID
    decision_line_id: uuid.UUID | None
    line_no: int
    product_id: uuid.UUID | None
    regime: str
    code: str | None
    not_listed: bool | None  # None: not classified
    status: CheckStatus
    licence_id: uuid.UUID | None = None

    def problem(self) -> dict[str, Any]:
        return {
            "line_id": str(self.line_id),
            "line_no": self.line_no,
            "product_id": str(self.product_id) if self.product_id else None,
            "regime": self.regime,
            "status": self.status.value,
        }


@dataclass(frozen=True, slots=True)
class Draw:
    """What a line would draw from a licence, in the licence's currency and unit (None: the
    licence has no such cap, or the line's amount can't be expressed in it)."""

    value: Decimal | None
    quantity: Decimal | None


# ---------------------------------------------------------------- pieces


def catch_all_complete(answers: Mapping[str, Any] | None) -> bool:
    return answers is not None and all(isinstance(answers.get(k), bool) for k in CATCH_ALL_KEYS)


def catch_all_flagged(answers: Mapping[str, Any] | None) -> bool:
    return answers is not None and any(answers.get(k) is True for k in CATCH_ALL_KEYS)


def licence_draw(line: LineFact, licence: LicenceFact, rates: Iterable[FxRate], on: date) -> Draw:
    """The line's value in the licence's currency (the newest rate within 30 days, rounded once)
    and its quantity in the licence's unit. Each is None when the licence has no use for it or
    it can't be computed (no price, no rate, a unit of another dimension)."""
    value: Decimal | None = None
    if licence.currency is not None and line.value is not None and line.currency is not None:
        converted = Converter(list(rates), licence.currency, on).convert(line.value, line.currency)
        value = converted.amount if converted is not None else None
    quantity: Decimal | None = None
    if licence.quantity_unit is not None:
        try:
            quantity = convert(line.quantity, line.unit, licence.quantity_unit)
        except (IncompatibleUnitsError, KeyError, ValueError):
            quantity = None
    return Draw(value=value, quantity=quantity)


def covers(
    licence: LicenceFact,
    *,
    regime: str,
    entity_id: uuid.UUID,
    destination: str | None,
    end_user_id: uuid.UUID | None,
    product_id: uuid.UUID,
    code: str | None,
) -> bool:
    """The licence, valid today, lets the seller entity send this item to this destination and
    end user under this regime (the balance is checked separately)."""
    if not licence.valid or licence.regime != regime or licence.entity_id != entity_id:
        return False
    if destination is None or destination not in licence.countries:
        return False
    if licence.end_users_named:
        if end_user_id is None or end_user_id not in licence.end_user_ids:
            return False
    elif licence.kind == LicenceKind.INDIVIDUAL.value:
        return False
    if licence.items_named:
        return (code is not None and code in licence.item_codes) or (
            product_id in licence.item_products
        )
    return licence.kind == LicenceKind.GENERAL.value


def _within(draws: Sequence[Decimal | None], balance: Decimal | None) -> bool:
    if balance is None:
        return True
    if any(d is None for d in draws):
        return False
    return sum((d for d in draws if d is not None), Decimal(0)) <= balance


# ---------------------------------------------------------------- the evaluation


def evaluate(facts: CheckFacts) -> list[LineResult]:
    """One result per line and regime, lines in order, regimes as declared."""
    results: list[LineResult] = []
    # Lines waiting on their licence's balance: (index in results, line, licence).
    pending: dict[uuid.UUID, list[tuple[int, LineFact]]] = defaultdict(list)
    for line in sorted(facts.lines, key=lambda ln: ln.line_no):
        for regime in facts.regimes:
            result, licence_id = _line(facts, line, regime)
            if licence_id is not None:
                pending[licence_id].append((len(results), line))
            results.append(result)
    for licence_id, waiting in pending.items():
        licence = facts.licences[licence_id]
        draws = [licence_draw(line, licence, facts.rates, facts.on) for _, line in waiting]
        enough = _within([d.value for d in draws], licence.value_balance) and _within(
            [d.quantity for d in draws], licence.quantity_balance
        )
        status = CheckStatus.OK if enough else CheckStatus.LICENCE_INSUFFICIENT
        for index, _ in waiting:
            r = results[index]
            results[index] = LineResult(
                line_id=r.line_id,
                decision_line_id=r.decision_line_id,
                line_no=r.line_no,
                product_id=r.product_id,
                regime=r.regime,
                code=r.code,
                not_listed=r.not_listed,
                status=status,
                licence_id=licence_id,
            )
    return results


def _line(facts: CheckFacts, line: LineFact, regime: str) -> tuple[LineResult, uuid.UUID | None]:
    """The line's status under one regime, and the licence whose balance still decides it."""

    def result(
        status: CheckStatus,
        cls: ClassFact | None = None,
        licence_id: uuid.UUID | None = None,
    ) -> LineResult:
        return LineResult(
            line_id=line.line_id,
            decision_line_id=line.decision_line_id,
            line_no=line.line_no,
            product_id=line.product_id,
            regime=regime,
            code=cls.code if cls is not None else None,
            not_listed=cls.not_listed if cls is not None else None,
            status=status,
            licence_id=licence_id,
        )

    if line.product_id is None:
        return result(CheckStatus.NEEDS_CLASSIFICATION), None
    cls = facts.classifications.get((line.product_id, regime))
    if cls is None:
        return result(CheckStatus.NEEDS_CLASSIFICATION), None
    if line.decision_line_id is None:
        return result(CheckStatus.NEEDS_ORDER_LINE, cls), None
    decision = facts.decisions.get((line.decision_line_id, regime))
    if decision is not None and (
        decision.product_id != line.product_id or decision.code != cls.code
    ):
        decision = None  # made for another product or code: decide again
    if decision is None:
        return result(CheckStatus.NEEDS_DECISION, cls), None
    if cls.not_listed:
        if not catch_all_complete(decision.catch_all):
            return result(CheckStatus.NEEDS_DECISION, cls), None
        if catch_all_flagged(decision.catch_all) and not decision.overridden:
            return result(CheckStatus.CATCH_ALL_FLAGGED, cls), None
        if not decision.licence_required:
            return result(CheckStatus.OK, cls), None
    elif not decision.licence_required:
        status = CheckStatus.OK if decision.reason else CheckStatus.NEEDS_DECISION
        return result(status, cls), None
    if line.quantity <= 0 and decision.licence_id is not None:
        # Nothing left to deliver: its shipments already drew the licence (which may be used up
        # by exactly that), so there is nothing to cover and no balance to take (ADR 0455).
        return result(CheckStatus.OK, cls, decision.licence_id), None
    licence = facts.licences.get(decision.licence_id) if decision.licence_id else None
    if licence is None or not covers(
        licence,
        regime=regime,
        entity_id=facts.entity_id,
        destination=facts.destination,
        end_user_id=facts.end_user_id,
        product_id=line.product_id,
        code=cls.code,
    ):
        return result(CheckStatus.LICENCE_INSUFFICIENT, cls, decision.licence_id), None
    return result(CheckStatus.OK, cls, licence.id), licence.id


def problems(results: Iterable[LineResult]) -> list[dict[str, Any]]:
    """What blocks: every result that isn't `ok`, as the 409's `details.problems`."""
    return [r.problem() for r in results if r.status is not CheckStatus.OK]
