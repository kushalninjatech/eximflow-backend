"""Rates with confidence intervals (ADR 0212; ADR 0210 §5.1 and §6). Pure.

Every AI accuracy number EximFlow shows or gates on is a proportion over a sample, and every one
carries its sample size and a Wilson score interval. Wilson (not the normal "Wald" interval) stays
inside [0, 1] and behaves at the edges that matter here: few samples, and rates near 1.

    centre = (p + z²/2n) / (1 + z²/n)
    half   = z · sqrt(p(1-p)/n + z²/4n²) / (1 + z²/n)

With no samples nothing is known: the interval is [0, 1] and the rate has no value. A gate on a
lower bound therefore never passes on zero samples (unless the threshold is 0).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Final

# Two-sided 95%: the 0.975 quantile of the standard normal distribution.
Z95: Final = NormalDist().inv_cdf(0.975)
DEFAULT_CONFIDENCE: Final = 0.95


@dataclass(frozen=True, slots=True)
class Interval:
    lower: float
    upper: float


@dataclass(frozen=True, slots=True)
class Rate:
    """`successes` out of `n`; `value` is None when there are no samples."""

    successes: int
    n: int
    value: float | None
    lower: float
    upper: float
    confidence: float


def _count(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    return value


def _check(successes: int, n: int) -> None:
    _count("successes", successes)
    _count("n", n)
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if not 0 <= successes <= n:
        raise ValueError(f"successes must be between 0 and n ({n}), got {successes}")


def z_score(confidence: float) -> float:
    """The two-sided normal quantile for a confidence level in (0, 1)."""
    if not (isinstance(confidence, int | float) and 0.0 < confidence < 1.0):
        raise ValueError(f"confidence must be between 0 and 1, got {confidence!r}")
    if math.isclose(confidence, DEFAULT_CONFIDENCE):
        return Z95
    return NormalDist().inv_cdf(0.5 + confidence / 2.0)


def wilson_interval(successes: int, n: int, *, z: float = Z95) -> Interval:
    _check(successes, n)
    if n == 0:
        return Interval(0.0, 1.0)
    p = successes / n
    z2 = z * z
    denominator = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denominator
    half = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n)) / denominator
    # Exact at the edges (floating point leaves 1e-17 crumbs otherwise).
    lower = 0.0 if successes == 0 else max(0.0, centre - half)
    upper = 1.0 if successes == n else min(1.0, centre + half)
    return Interval(lower, upper)


def rate(successes: int, n: int, *, confidence: float = DEFAULT_CONFIDENCE) -> Rate:
    z = z_score(confidence)
    interval = wilson_interval(successes, n, z=z)
    return Rate(
        successes=successes,
        n=n,
        value=successes / n if n else None,
        lower=interval.lower,
        upper=interval.upper,
        confidence=confidence,
    )


def lower_bound_at_least(
    successes: int, n: int, threshold: float, *, confidence: float = DEFAULT_CONFIDENCE
) -> bool:
    """A gate condition: the Wilson lower bound reaches `threshold`."""
    return rate(successes, n, confidence=confidence).lower >= threshold
