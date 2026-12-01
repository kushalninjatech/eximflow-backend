"""Pass/fail of a result against a spec parameter, and of an inspection (ADR 0133 §3). Pure.

A numeric result is read as a range: `99.82` is the single value, `< 0.05` everything below 0.05,
`NLT 98` 98 and above. The parameter's limits are a range too (each end inclusive or not). The
result passes when its whole range is inside the limits, fails when none of it is, and otherwise
can't be judged (a detection limit above a maximum): a person decides, nothing is guessed.

Before comparing, the result is converted into the parameter's unit (`measures`, exact) and, when
the parameter has a rounding rule, an exact value is rounded half up to that many decimals.

Numbers are read strictly: a dot is the decimal mark; a comma only separates thousands in a
number that also has a decimal part (`1,234.5`). `0,5` and `1,500` are ambiguous and refused.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Final

from app.core.quality_constants import InspectionOutcome, ParameterKind, ResultOutcome
from app.services.quality.measures import convert, plain, same_unit


@dataclass(frozen=True, slots=True)
class ParameterRule:
    """What a result is judged against (a spec parameter, without its identity)."""

    kind: ParameterKind
    unit: str | None = None
    min_value: Decimal | None = None
    max_value: Decimal | None = None
    min_inclusive: bool = True
    max_inclusive: bool = True
    round_to: int | None = None
    accepted_values: tuple[str, ...] = ()

    @property
    def judged(self) -> bool:
        """Whether a result can pass or fail (else it is only reported)."""
        if self.kind is ParameterKind.TEXT:
            return bool(self.accepted_values)
        return self.min_value is not None or self.max_value is not None


@dataclass(frozen=True, slots=True)
class NumericReading:
    """A reported number as a range; an open end is None."""

    lo: Decimal | None
    lo_inclusive: bool
    hi: Decimal | None
    hi_inclusive: bool
    # The unit printed after the number, as printed.
    unit: str | None = None

    @property
    def exact(self) -> Decimal | None:
        if self.lo is not None and self.lo == self.hi and self.lo_inclusive and self.hi_inclusive:
            return self.lo
        return None


@dataclass(frozen=True, slots=True)
class Evaluation:
    outcome: ResultOutcome
    # Why it failed or wasn't judged: below_min, above_max, not_accepted, unreadable,
    # unit_conflict, unit_not_convertible, straddles_limit.
    reason: str | None = None
    # The exact value in the parameter's unit (rounded when the parameter says so), if any.
    value: Decimal | None = None


# Comparators, longest first; each maps to (side, inclusive): side "<" = an upper bound.
_COMPARATORS: Final[tuple[tuple[str, tuple[str, bool]], ...]] = (
    ("not more than", ("<", True)),
    ("not less than", (">", True)),
    ("greater than", (">", False)),
    ("more than", (">", False)),
    ("less than", ("<", False)),
    ("nmt", ("<", True)),
    ("nlt", (">", True)),
    ("max.", ("<", True)),
    ("min.", (">", True)),
    ("max", ("<", True)),
    ("min", (">", True)),
    ("<=", ("<", True)),
    ("=<", ("<", True)),
    (">=", (">", True)),
    ("=>", (">", True)),
    ("<", ("<", False)),
    (">", (">", False)),
    ("=", ("=", True)),
)
_NUMBER = re.compile(
    r"[+-]?(?:\d{1,3}(?:,\d{3})+\.\d+|\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?",
)
_UNIT_START = re.compile(r"^[^\W\d_]|^[%°º/µμ]")
# Comparison signs and the dashes printed as minus signs (U+2212, U+2013, U+2012).
_TRANSLATE = str.maketrans({"≤": "<=", "≥": ">=", "\u2212": "-", "\u2013": "-", "\u2012": "-"})


def parse_numeric(raw: str) -> NumericReading | None:
    """A reported number with an optional comparator and unit, or None when it isn't one."""
    text = raw.translate(_TRANSLATE).strip()
    lowered = text.casefold()
    side, inclusive = "=", True
    for word, (s, inc) in _COMPARATORS:
        if lowered.startswith(word):
            side, inclusive = s, inc
            text = text[len(word) :].strip()
            break
    match = _NUMBER.match(text)
    if match is None:
        return None
    rest = text[match.end() :].strip()
    if rest and not _UNIT_START.match(rest):
        return None
    try:
        value = Decimal(match.group(0).replace(",", ""))
    except InvalidOperation:  # pragma: no cover - the pattern admits only valid numbers
        return None
    unit = rest or None
    if side == "<":
        return NumericReading(None, False, value, inclusive, unit)
    if side == ">":
        return NumericReading(value, inclusive, None, False, unit)
    return NumericReading(value, True, value, True, unit)


def _normal_text(value: str) -> str:
    return " ".join(re.sub(r"[.,;:!]", " ", value.casefold()).split())


def _convert(reading: NumericReading, src: str | None, dst: str) -> NumericReading | None:
    lo = convert(reading.lo, src, dst) if reading.lo is not None else None
    hi = convert(reading.hi, src, dst) if reading.hi is not None else None
    if (reading.lo is not None and lo is None) or (reading.hi is not None and hi is None):
        return None
    return NumericReading(lo, reading.lo_inclusive, hi, reading.hi_inclusive, dst)


def _contained(r: NumericReading, rule: ParameterRule) -> bool:
    low = rule.min_value
    if low is not None:
        if r.lo is None or r.lo < low:
            return False
        if r.lo == low and r.lo_inclusive and not rule.min_inclusive:
            return False
    high = rule.max_value
    if high is not None:
        if r.hi is None or r.hi > high:
            return False
        if r.hi == high and r.hi_inclusive and not rule.max_inclusive:
            return False
    return True


def _below(r: NumericReading, rule: ParameterRule) -> bool:
    low = rule.min_value
    if low is None or r.hi is None:
        return False
    return r.hi < low or (r.hi == low and not (r.hi_inclusive and rule.min_inclusive))


def _above(r: NumericReading, rule: ParameterRule) -> bool:
    high = rule.max_value
    if high is None or r.lo is None:
        return False
    return r.lo > high or (r.lo == high and not (r.lo_inclusive and rule.max_inclusive))


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def evaluate(rule: ParameterRule, result: str, result_unit: str | None = None) -> Evaluation:
    """Judge one reported result (`result_unit` when it was given apart from the text)."""
    if rule.kind is ParameterKind.TEXT:
        if not rule.accepted_values:
            return Evaluation(ResultOutcome.REPORTED)
        accepted = {_normal_text(v) for v in rule.accepted_values}
        if _normal_text(result) in accepted:
            return Evaluation(ResultOutcome.PASS)
        return Evaluation(ResultOutcome.FAIL, "not_accepted")

    reading = parse_numeric(result)
    if not rule.judged:
        exact = reading.exact if reading is not None else None
        return Evaluation(ResultOutcome.REPORTED, value=plain(exact) if exact is not None else None)
    if reading is None:
        return Evaluation(ResultOutcome.NOT_EVALUATED, "unreadable")
    if (
        result_unit is not None
        and reading.unit is not None
        and not same_unit(result_unit, reading.unit)
    ):
        return Evaluation(ResultOutcome.NOT_EVALUATED, "unit_conflict")
    unit = result_unit or reading.unit
    if rule.unit is not None and unit is not None:
        converted = _convert(reading, unit, rule.unit)
        if converted is None:
            return Evaluation(ResultOutcome.NOT_EVALUATED, "unit_not_convertible")
        reading = converted
    exact = reading.exact
    if exact is not None and rule.round_to is not None:
        exact = _round(exact, rule.round_to)
        reading = NumericReading(exact, True, exact, True, reading.unit)
    value = plain(exact) if exact is not None else None
    if _contained(reading, rule):
        return Evaluation(ResultOutcome.PASS, value=value)
    if _below(reading, rule):
        return Evaluation(ResultOutcome.FAIL, "below_min", value)
    if _above(reading, rule):
        return Evaluation(ResultOutcome.FAIL, "above_max", value)
    return Evaluation(ResultOutcome.NOT_EVALUATED, "straddles_limit", value)


def inspection_outcome[K](
    parameters: Sequence[tuple[K, bool]], results: Mapping[K, ResultOutcome]
) -> InspectionOutcome:
    """`parameters`: (key, required) for every parameter of the spec version; `results`: the
    outcome of each parameter that has a result. Any failure fails; anything undecided or a
    required parameter without a result leaves it incomplete; otherwise it passes."""
    if not parameters:
        return InspectionOutcome.INCOMPLETE
    outcomes = [results[key] for key, _ in parameters if key in results]
    if ResultOutcome.FAIL in outcomes:
        return InspectionOutcome.FAIL
    if ResultOutcome.NOT_EVALUATED in outcomes:
        return InspectionOutcome.INCOMPLETE
    if any(required and key not in results for key, required in parameters):
        return InspectionOutcome.INCOMPLETE
    return InspectionOutcome.PASS
