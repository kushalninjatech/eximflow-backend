"""Wilson score intervals for AI accuracy rates (ADR 0212, ADR 0210 §5.1 and §6).

Written before `app/core/stats.py`. Reference values are the textbook Wilson interval at 95%
(z = 1.959964); they match published tables (e.g. 8 of 10 -> 0.490..0.943).
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.stats import (
    Z95,
    Interval,
    Rate,
    lower_bound_at_least,
    rate,
    wilson_interval,
    z_score,
)

REFERENCE = [
    # (successes, n, lower, upper)
    (0, 10, 0.0, 0.2775328),
    (10, 10, 0.7224672, 1.0),
    (5, 10, 0.2365931, 0.7634069),
    (8, 10, 0.4901625, 0.9433178),
    (1, 1, 0.2065493, 1.0),
    (0, 1, 0.0, 0.7934507),
    (95, 100, 0.8882495, 0.9784563),
    (29, 30, 0.8332961, 0.9940914),
    (30, 30, 0.8864866, 1.0),
    (196, 200, 0.9497129, 0.9921956),
    (0, 200, 0.0, 0.0188453),
]


@pytest.mark.parametrize(("k", "n", "lower", "upper"), REFERENCE)
def test_matches_reference_values(k: int, n: int, lower: float, upper: float) -> None:
    got = wilson_interval(k, n)
    assert got.lower == pytest.approx(lower, abs=1e-6)
    assert got.upper == pytest.approx(upper, abs=1e-6)


def test_z95_is_the_two_sided_95_percent_quantile() -> None:
    assert pytest.approx(1.959963984540054, abs=1e-12) == Z95
    assert z_score(0.95) == pytest.approx(Z95, abs=1e-12)
    assert z_score(0.90) == pytest.approx(1.6448536, abs=1e-6)


# ---------------------------------------------------------------- edge cases


def test_no_samples_means_nothing_is_known() -> None:
    assert wilson_interval(0, 0) == Interval(0.0, 1.0)
    r = rate(0, 0)
    assert r.value is None
    assert (r.lower, r.upper) == (0.0, 1.0)
    assert r.n == 0
    assert r.successes == 0


def test_one_sample_either_way() -> None:
    hit = rate(1, 1)
    assert hit.value == 1.0
    assert hit.upper == 1.0
    assert hit.lower == pytest.approx(0.2065493, abs=1e-6)
    miss = rate(0, 1)
    assert miss.value == 0.0
    assert miss.lower == 0.0
    assert miss.upper == pytest.approx(0.7934507, abs=1e-6)


def test_perfect_record_never_reaches_a_lower_bound_of_one() -> None:
    # 30/30 is the gate-row-1 sample size: the lower bound is still well below 0.95.
    assert rate(30, 30).lower < 0.95
    assert rate(30, 30).upper == 1.0


@pytest.mark.parametrize(
    ("k", "n"),
    [(-1, 5), (6, 5), (0, -1), (1, 0)],
)
def test_impossible_counts_are_refused(k: int, n: int) -> None:
    with pytest.raises(ValueError, match="must be"):
        wilson_interval(k, n)
    with pytest.raises(ValueError, match="must be"):
        rate(k, n)


@pytest.mark.parametrize("confidence", [0.0, 1.0, -0.5, 1.5, math.nan])
def test_confidence_must_be_between_zero_and_one(confidence: float) -> None:
    with pytest.raises(ValueError, match="confidence"):
        z_score(confidence)
    with pytest.raises(ValueError, match="confidence"):
        rate(5, 10, confidence=confidence)


def test_booleans_are_not_counts() -> None:
    with pytest.raises(TypeError):
        wilson_interval(True, 2)  # type: ignore[arg-type]


def test_rate_carries_its_confidence_and_rounds_nothing() -> None:
    r = rate(2, 3, confidence=0.9)
    assert isinstance(r, Rate)
    assert r.confidence == 0.9
    assert r.value == pytest.approx(2 / 3)
    assert r.lower < r.value < r.upper


def test_lower_bound_gate_helper() -> None:
    assert lower_bound_at_least(196, 200, 0.94)
    assert not lower_bound_at_least(196, 200, 0.95)
    assert not lower_bound_at_least(0, 0, 0.0001)  # no samples never passes a gate
    assert lower_bound_at_least(0, 0, 0.0)


# ---------------------------------------------------------------- properties


counts = st.integers(min_value=1, max_value=5000).flatmap(
    lambda n: st.tuples(st.integers(min_value=0, max_value=n), st.just(n))
)


@given(counts)
def test_interval_is_inside_zero_one_and_contains_the_estimate(kn: tuple[int, int]) -> None:
    k, n = kn
    i = wilson_interval(k, n)
    assert 0.0 <= i.lower <= k / n <= i.upper <= 1.0


@given(counts)
def test_interval_is_symmetric_in_successes_and_failures(kn: tuple[int, int]) -> None:
    k, n = kn
    a, b = wilson_interval(k, n), wilson_interval(n - k, n)
    assert a.lower == pytest.approx(1.0 - b.upper, abs=1e-12)
    assert a.upper == pytest.approx(1.0 - b.lower, abs=1e-12)


@given(st.integers(min_value=1, max_value=2000), st.integers(min_value=2, max_value=10))
def test_more_samples_at_the_same_rate_narrow_the_interval(n: int, factor: int) -> None:
    small, large = wilson_interval(n, 2 * n), wilson_interval(n * factor, 2 * n * factor)
    assert large.upper - large.lower < small.upper - small.lower


@given(counts)
def test_higher_confidence_widens_the_interval(kn: tuple[int, int]) -> None:
    k, n = kn
    narrow = rate(k, n, confidence=0.80)
    wide = rate(k, n, confidence=0.99)
    assert wide.lower <= narrow.lower
    assert wide.upper >= narrow.upper
