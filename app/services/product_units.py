"""Unit conversions of one product (ADR 0082), pure.

A product is sold in its own UN/ECE Rec 20 unit (`base`, e.g. KGM). Its conversions say how many
base units one other unit is (1 XBG = 25 KGM; 1 C62 = 0.5 KGM for a 500 g tin). Units of the same
kind convert through their fixed SI factors from the reference table (1 TNE = 1000 KGM), so a
person never types those, and a typed one must agree with them.

`UnitConverter.factor(unit)` is how many base units one `unit` is, found in this order: the base
itself; a typed conversion; a fixed conversion to the base; a fixed conversion to a unit with a
typed conversion (TNE through KGM when the base is C62). Anything else is not convertible (None).
Arithmetic is exact `Decimal` at 40 digits; callers quantize what they print.
"""

from __future__ import annotations

import decimal
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

_CONTEXT = decimal.Context(prec=40, rounding=decimal.ROUND_HALF_EVEN)
FACTOR_PLACES = Decimal("0.000000000001")  # NUMERIC(24, 12)


@dataclass(frozen=True, slots=True)
class UnitFacts:
    """A reference unit: its kind and its fixed factor to the kind's base (None: no fixed one)."""

    code: str
    kind: str
    factor_to_base: Decimal | None


def fixed_ratio(a: UnitFacts | None, b: UnitFacts | None) -> Decimal | None:
    """How many `b` one `a` is, when both have fixed factors in the same kind."""
    if a is None or b is None or a.kind != b.kind:
        return None
    if a.factor_to_base is None or b.factor_to_base is None:
        return None
    return _CONTEXT.divide(a.factor_to_base, b.factor_to_base)


class UnitConverter:
    def __init__(
        self,
        base: str,
        conversions: Mapping[str, Decimal],
        reference: Mapping[str, UnitFacts],
    ) -> None:
        self.base = base
        self._conversions = dict(conversions)
        self._reference = reference

    def factor(self, unit: str) -> Decimal | None:
        if unit == self.base:
            return Decimal(1)
        if unit in self._conversions:
            return self._conversions[unit]
        facts = self._reference.get(unit)
        direct = fixed_ratio(facts, self._reference.get(self.base))
        if direct is not None:
            return direct
        for typed, factor in self._conversions.items():
            ratio = fixed_ratio(facts, self._reference.get(typed))
            if ratio is not None:
                return _CONTEXT.multiply(ratio, factor)
        return None

    def convert(self, quantity: Decimal, from_unit: str, to_unit: str) -> Decimal | None:
        """`quantity` of `from_unit` expressed in `to_unit` (None when not convertible)."""
        if from_unit == to_unit:
            return quantity
        source, target = self.factor(from_unit), self.factor(to_unit)
        if source is None or target is None:
            return None
        return _CONTEXT.divide(_CONTEXT.multiply(quantity, source), target)


@dataclass(frozen=True, slots=True)
class ConversionIssue:
    unit: str
    code: str  # copy key in `copy.PRODUCT_CATALOG`
    expected: Decimal | None = None
    other: str | None = None


def check_conversions(
    base: str,
    conversions: Iterable[tuple[str, Decimal | None]],
    reference: Mapping[str, UnitFacts],
) -> tuple[dict[str, Decimal], list[ConversionIssue]]:
    """Validate typed conversions and fill the ones fixed by SI factors.

    Returns the complete map (unit -> factor) and the problems: an unknown unit, the base itself,
    a duplicate, a factor missing where none is fixed, a factor that contradicts the fixed one, and
    two typed units of one kind that disagree with each other.
    """
    out: dict[str, Decimal] = {}
    issues: list[ConversionIssue] = []
    base_facts = reference.get(base)
    for unit, factor in conversions:
        facts = reference.get(unit)
        if facts is None:
            issues.append(ConversionIssue(unit, "unit_unknown"))
            continue
        if unit == base:
            issues.append(ConversionIssue(unit, "unit_is_base"))
            continue
        if unit in out:
            issues.append(ConversionIssue(unit, "unit_duplicate"))
            continue
        fixed = fixed_ratio(facts, base_facts)
        if fixed is not None:
            expected = fixed.quantize(FACTOR_PLACES)
            if factor is not None and factor.quantize(FACTOR_PLACES) != expected:
                issues.append(ConversionIssue(unit, "factor_fixed", expected=expected))
                continue
            out[unit] = expected
            continue
        if factor is None:
            issues.append(ConversionIssue(unit, "factor_required"))
            continue
        if factor <= 0:
            issues.append(ConversionIssue(unit, "factor_positive"))
            continue
        out[unit] = factor
    issues += _disagreements(out, reference)
    return out, issues


def _disagreements(
    typed: Mapping[str, Decimal], reference: Mapping[str, UnitFacts]
) -> list[ConversionIssue]:
    units = sorted(typed)
    issues: list[ConversionIssue] = []
    for i, a in enumerate(units):
        for b in units[i + 1 :]:
            ratio = fixed_ratio(reference.get(a), reference.get(b))
            if ratio is None:
                continue
            expected = _CONTEXT.multiply(ratio, typed[b]).quantize(FACTOR_PLACES)
            if typed[a].quantize(FACTOR_PLACES) != expected:
                issues.append(ConversionIssue(a, "factor_disagrees", expected=expected, other=b))
    return issues


# --- #47 custom units convert


class CustomUnitRow(Protocol):
    """A workspace's own unit (a `master_list_entries` row of kind `unit`)."""

    code: str
    name: str
    unit_kind: str | None
    base_code: str | None
    factor_to_base: Decimal | None
    archived_at: datetime | None


def chosen_custom_units(
    reference: Mapping[str, UnitFacts],
    custom: Iterable[CustomUnitRow],
    *,
    live_only: bool = False,
    keep: Collection[str] = (),
) -> dict[str, CustomUnitRow]:
    """The one row that stands for each custom code: a standard code always wins, rows whose base
    is unknown are skipped, a live row beats an archived one, and among archived ones the latest
    `archived_at` wins. `live_only` drops archived rows, except for the codes in `keep` (units a
    product already uses stay valid)."""
    chosen: dict[str, CustomUnitRow] = {}
    for row in custom:
        if row.code in reference or row.base_code not in reference:
            continue
        if row.unit_kind is None or row.factor_to_base is None:
            continue
        if live_only and row.archived_at is not None and row.code not in keep:
            continue
        seen = chosen.get(row.code)
        if seen is None or _prefer(row, seen):
            chosen[row.code] = row
    return chosen


def with_custom_units(
    reference: Mapping[str, UnitFacts],
    custom: Iterable[CustomUnitRow],
    *,
    live_only: bool = False,
    keep: Collection[str] = (),
) -> dict[str, UnitFacts]:
    """`reference` plus the tenant's custom units, each as the facts of its standard base.

    A custom unit is `factor_to_base` of its base unit (BAG50 = 50 KGM), so its own factor to the
    kind's base is the product of the two, exact. A base without a fixed factor gives a custom unit
    without one. Row choice: `chosen_custom_units`.
    """
    out = dict(reference)
    for code, row in chosen_custom_units(reference, custom, live_only=live_only, keep=keep).items():
        if row.base_code is None or row.factor_to_base is None:
            continue  # unreachable: filtered above, kept for the type checker
        base = reference[row.base_code]
        factor = (
            None
            if base.factor_to_base is None
            else _CONTEXT.multiply(row.factor_to_base, base.factor_to_base)
        )
        out[code] = UnitFacts(code=code, kind=base.kind, factor_to_base=factor)
    return out


def _prefer(new: CustomUnitRow, old: CustomUnitRow) -> bool:
    """Whether `new` should replace `old` for the same code."""
    if old.archived_at is None:
        return False
    if new.archived_at is None:
        return True
    return new.archived_at > old.archived_at
