"""Pass/fail of one result against one spec parameter, and the inspection outcome (ADR 0133 §3).

Deterministic and pure: the same parameter and result always give the same outcome. Boundaries
follow the parameter's inclusivity; a detection limit (`< 0.05`) passes or fails only when the
whole range it stands for is inside or outside the limits; units convert exactly or not at all.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.quality_constants import InspectionOutcome, ParameterKind, ResultOutcome
from app.services.quality.evaluation import (
    ParameterRule,
    evaluate,
    inspection_outcome,
    parse_numeric,
)

P = ResultOutcome.PASS
F = ResultOutcome.FAIL
NE = ResultOutcome.NOT_EVALUATED
R = ResultOutcome.REPORTED


def numeric(
    min_value: str | None = None,
    max_value: str | None = None,
    *,
    unit: str | None = "%",
    min_inclusive: bool = True,
    max_inclusive: bool = True,
    round_to: int | None = None,
) -> ParameterRule:
    return ParameterRule(
        kind=ParameterKind.NUMERIC,
        unit=unit,
        min_value=Decimal(min_value) if min_value is not None else None,
        max_value=Decimal(max_value) if max_value is not None else None,
        min_inclusive=min_inclusive,
        max_inclusive=max_inclusive,
        round_to=round_to,
    )


def text(*accepted: str) -> ParameterRule:
    return ParameterRule(kind=ParameterKind.TEXT, accepted_values=tuple(accepted))


# ---------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("raw", "lo", "lo_incl", "hi", "hi_incl", "unit"),
    [
        ("99.82", "99.82", True, "99.82", True, None),
        ("  99.82 % ", "99.82", True, "99.82", True, "%"),
        ("0.3ppm", "0.3", True, "0.3", True, "ppm"),
        ("< 0.05", None, False, "0.05", False, None),
        ("<0.05 %", None, False, "0.05", False, "%"),
        ("≤ 10", None, False, "10", True, None),
        ("<= 10", None, False, "10", True, None),
        ("NMT 10", None, False, "10", True, None),
        ("not more than 10 ppm", None, False, "10", True, "ppm"),
        ("> 98", "98", False, None, False, None),
        ("≥ 98.0", "98.0", True, None, False, None),
        ("NLT 98", "98", True, None, False, None),
        ("\u22124.5", "-4.5", True, "-4.5", True, None),
        ("1,234.5", "1234.5", True, "1234.5", True, None),
        ("1.2e-3", "0.0012", True, "0.0012", True, None),
        (".5", "0.5", True, "0.5", True, None),
    ],
)
def test_parse_numeric(
    raw: str, lo: str | None, lo_incl: bool, hi: str | None, hi_incl: bool, unit: str | None
) -> None:
    parsed = parse_numeric(raw)
    assert parsed is not None
    assert parsed.lo == (Decimal(lo) if lo is not None else None)
    assert parsed.hi == (Decimal(hi) if hi is not None else None)
    assert (parsed.lo_inclusive, parsed.hi_inclusive) == (lo_incl, hi_incl)
    assert parsed.unit == unit


@pytest.mark.parametrize(
    "raw",
    ["", "Complies", "0,5", "1,500", "0.2 - 0.4", "ND", "abc 12", "12 34", "1.2.3", "--4"],
)
def test_unreadable_or_ambiguous_numbers_are_refused(raw: str) -> None:
    assert parse_numeric(raw) is None


# ---------------------------------------------------------------- boundaries


@pytest.mark.parametrize(
    ("rule", "result", "expected"),
    [
        # Inclusive limits (the default): the limit itself passes.
        (numeric("99.5", None), "99.5", P),
        (numeric("99.5", None), "99.49", F),
        (numeric("99.5", None), "99.51", P),
        (numeric(None, "0.5"), "0.5", P),
        (numeric(None, "0.5"), "0.50001", F),
        (numeric("2", "4"), "2", P),
        (numeric("2", "4"), "4", P),
        (numeric("2", "4"), "1.9999", F),
        (numeric("2", "4"), "4.0001", F),
        # Exclusive limits: the limit itself fails.
        (numeric("99.5", None, min_inclusive=False), "99.5", F),
        (numeric(None, "0.5", max_inclusive=False), "0.5", F),
        (numeric(None, "0.5", max_inclusive=False), "0.4999", P),
        # Trailing zeros don't matter.
        (numeric(None, "0.5"), "0.500", P),
        # Negative values.
        (numeric("-5", "-1"), "-3", P),
        (numeric("-5", "-1"), "-0.5", F),
    ],
)
def test_numeric_limits_and_their_boundaries(
    rule: ParameterRule, result: str, expected: ResultOutcome
) -> None:
    assert evaluate(rule, result).outcome is expected


@pytest.mark.parametrize(
    ("rule", "result", "expected", "reason"),
    [
        # A detection limit at or below a maximum passes: the true value is below it.
        (numeric(None, "0.5"), "< 0.5", P, None),
        (numeric(None, "0.5"), "<0.1", P, None),
        (numeric(None, "0.5", max_inclusive=False), "< 0.5", P, None),
        # Above the maximum it can't be judged: the true value may be either side.
        (numeric(None, "0.5"), "< 1", NE, "straddles_limit"),
        # "≤ 0.5" against "< 0.5" exclusive: 0.5 itself would fail, so undecided.
        (numeric(None, "0.5", max_inclusive=False), "≤ 0.5", NE, "straddles_limit"),
        # Against a minimum, a value known to be below it fails.
        (numeric("98", None), "< 98", F, "below_min"),
        (numeric("98", None), "< 99", NE, "straddles_limit"),
        (numeric("98", None), "> 98", P, None),
        (numeric("98", None, min_inclusive=False), "≥ 98", NE, "straddles_limit"),
        (numeric(None, "10"), "> 10", F, "above_max"),
    ],
)
def test_detection_limits_are_ranges(
    rule: ParameterRule, result: str, expected: ResultOutcome, reason: str | None
) -> None:
    ev = evaluate(rule, result)
    assert (ev.outcome, ev.reason) == (expected, reason)


@pytest.mark.parametrize(
    ("round_to", "result", "expected"),
    [
        (1, "0.54", P),  # rounds to 0.5
        (1, "0.55", F),  # half up to 0.6
        (2, "0.504", P),
        (2, "0.505", F),
        (None, "0.54", F),
        (0, "0.4", P),
    ],
)
def test_rounding_rule_applies_before_comparing(
    round_to: int | None, result: str, expected: ResultOutcome
) -> None:
    assert evaluate(numeric(None, "0.5", round_to=round_to), result).outcome is expected


# ---------------------------------------------------------------- units


@pytest.mark.parametrize(
    ("rule", "result", "result_unit", "expected"),
    [
        (numeric(None, "0.05", unit="%"), "400", "ppm", P),  # 400 ppm = 0.04 %
        (numeric(None, "0.05", unit="%"), "600", "ppm", F),
        (numeric(None, "0.05", unit="%"), "500 mg/kg", None, P),  # exactly 0.05 %
        (numeric(None, "500", unit="ppm"), "0.05", "%", P),
        (numeric(None, "500", unit="ppm"), "0.051", "% w/w", F),
        (numeric("55", "57", unit="°C"), "132.8", "°F", P),  # 56 °C
        (numeric("55", "57", unit="°C"), "136", "°F", F),
        (numeric(None, "0.05", unit="%"), "0.5", "mg/L", NE),  # needs a density
        (numeric(None, "10", unit="Hazen"), "5", "hazen", P),
        (numeric(None, "10", unit="Hazen"), "5", "APHA", NE),
    ],
)
def test_results_convert_into_the_parameters_unit(
    rule: ParameterRule, result: str, result_unit: str | None, expected: ResultOutcome
) -> None:
    assert evaluate(rule, result, result_unit).outcome is expected


def test_unit_mismatch_says_why() -> None:
    ev = evaluate(numeric(None, "0.05", unit="%"), "0.5", "mg/L")
    assert ev.reason == "unit_not_convertible"


def test_unit_in_the_text_and_a_different_declared_unit_conflict() -> None:
    ev = evaluate(numeric(None, "0.05", unit="%"), "400 ppm", "%")
    assert (ev.outcome, ev.reason) == (NE, "unit_conflict")


def test_a_parameter_without_a_unit_ignores_the_results_unit() -> None:
    rule = numeric("5.5", "7.5", unit=None)
    assert evaluate(rule, "6.8 pH").outcome is P


def test_converted_value_is_kept_in_the_parameters_unit() -> None:
    ev = evaluate(numeric(None, "0.05", unit="%"), "400", "ppm")
    assert ev.value == Decimal("0.04")


# ---------------------------------------------------------------- text and reported values


@pytest.mark.parametrize(
    ("rule", "result", "expected"),
    [
        (text("Complies"), "complies", P),
        (text("Clear colourless liquid"), "Clear, colourless liquid.", P),
        (text("Complies", "Conforms"), "CONFORMS", P),
        (text("Complies"), "Does not comply", F),
        (text("Positive"), "Negative", F),
        (text(), "White powder", R),
        (numeric(), "99.8", R),
        (numeric(), "Complies", R),
    ],
)
def test_text_parameters_and_reported_values(
    rule: ParameterRule, result: str, expected: ResultOutcome
) -> None:
    assert evaluate(rule, result).outcome is expected


@pytest.mark.parametrize("result", ["Complies", "ND", "0,05", ""])
def test_a_numeric_limit_with_an_unreadable_result_is_not_judged(result: str) -> None:
    ev = evaluate(numeric(None, "0.5"), result)
    assert (ev.outcome, ev.reason) == (NE, "unreadable")


# ---------------------------------------------------------------- the inspection outcome


def test_outcome_fail_wins_over_everything() -> None:
    assert inspection_outcome([(1, True), (2, True)], {1: F}) is InspectionOutcome.FAIL


def test_outcome_incomplete_when_a_required_result_is_missing_or_undecided() -> None:
    assert inspection_outcome([(1, True), (2, True)], {1: P}) is InspectionOutcome.INCOMPLETE
    assert inspection_outcome([(1, True)], {1: NE}) is InspectionOutcome.INCOMPLETE
    # An optional parameter that was tested but can't be judged still needs a person.
    assert inspection_outcome([(1, True), (2, False)], {1: P, 2: NE}) is (
        InspectionOutcome.INCOMPLETE
    )


def test_outcome_pass_when_every_required_result_passes() -> None:
    assert inspection_outcome([(1, True), (2, False)], {1: P}) is InspectionOutcome.PASS
    assert inspection_outcome([(1, True), (2, True)], {1: P, 2: R}) is InspectionOutcome.PASS
    assert inspection_outcome([], {}) is InspectionOutcome.INCOMPLETE


# ---------------------------------------------------------------- properties


limits = st.decimals(min_value=-1000, max_value=1000, places=3, allow_nan=False)


@given(lo=limits, hi=limits, value=limits)
def test_an_exact_value_passes_exactly_when_it_is_inside_the_closed_range(
    lo: Decimal, hi: Decimal, value: Decimal
) -> None:
    lo, hi = min(lo, hi), max(lo, hi)
    rule = numeric(str(lo), str(hi))
    expected = P if lo <= value <= hi else F
    assert evaluate(rule, str(value)).outcome is expected


@given(limit=limits, bound=limits)
def test_a_detection_limit_never_passes_unless_its_whole_range_passes(
    limit: Decimal, bound: Decimal
) -> None:
    outcome = evaluate(numeric(None, str(limit)), f"< {bound}").outcome
    assert outcome is (P if bound <= limit else NE)
