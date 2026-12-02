"""pass^k over repeated trials (plan §7: desks gate on pass^5; ADR 0210 §5.1 "golden pass^5").

pass^k is the chance that *all* k independent trials of a scenario succeed (τ-bench, Yao et al.
2024, arXiv:2406.12045). From n ≥ k trials with c successes the unbiased estimate is
C(c, k) / C(n, k); with exactly k trials it is 1 when every trial passed and 0 otherwise. A suite's
pass^k is the mean over its scenarios. pass@k (at least one of k succeeds, Chen et al. 2021,
1 - C(n-c, k) / C(n, k)) is reported beside it: a large gap between the two means a flaky desk,
which is what the gate exists to catch.

`run_pass_k` runs each scenario k times (sequentially: trials share a database and a clock) and
returns the report; the arithmetic is exact (fractions) and returned as floats.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from math import comb
from typing import Protocol


class Graded(Protocol):
    @property
    def passed(self) -> bool: ...


def _check(n: int, c: int, k: int) -> None:
    if n < 1:
        raise ValueError("at least one trial is needed")
    if not 0 <= c <= n:
        raise ValueError("successes must be between 0 and the number of trials")
    if not 1 <= k <= n:
        raise ValueError("k must be between 1 and the number of trials")


def pass_hat_k_exact(n: int, c: int, k: int) -> Fraction:
    """C(c, k) / C(n, k): the chance k trials drawn from these n all passed."""
    _check(n, c, k)
    return Fraction(comb(c, k), comb(n, k))


def pass_at_k_exact(n: int, c: int, k: int) -> Fraction:
    """1 - C(n - c, k) / C(n, k): the chance at least one of k trials passed."""
    _check(n, c, k)
    return 1 - Fraction(comb(n - c, k), comb(n, k))


def pass_hat_k(n: int, c: int, k: int) -> float:
    return float(pass_hat_k_exact(n, c, k))


def pass_at_k(n: int, c: int, k: int) -> float:
    return float(pass_at_k_exact(n, c, k))


@dataclass(frozen=True)
class ScenarioTrials:
    scenario: str
    outcomes: tuple[bool, ...]
    tags: frozenset[str] = frozenset()

    @property
    def n(self) -> int:
        return len(self.outcomes)

    @property
    def c(self) -> int:
        return sum(self.outcomes)

    def pass_hat(self, k: int) -> Fraction:
        return pass_hat_k_exact(self.n, self.c, k)

    def pass_at(self, k: int) -> Fraction:
        return pass_at_k_exact(self.n, self.c, k)


@dataclass(frozen=True)
class PassKReport:
    k: int
    scenarios: tuple[ScenarioTrials, ...] = ()

    def _mean(self, values: Iterable[Fraction]) -> float | None:
        items = list(values)
        if not items:
            return None
        return float(sum(items, Fraction(0)) / len(items))

    @property
    def pass_hat_k(self) -> float | None:
        """Mean pass^k over scenarios (None for an empty suite: nothing was measured)."""
        return self._mean(s.pass_hat(self.k) for s in self.scenarios)

    @property
    def pass_at_k(self) -> float | None:
        return self._mean(s.pass_at(self.k) for s in self.scenarios)

    @property
    def always_failed(self) -> list[str]:
        return [s.scenario for s in self.scenarios if s.c == 0]

    @property
    def flaky(self) -> list[str]:
        return [s.scenario for s in self.scenarios if 0 < s.c < s.n]

    def tagged(self, tag: str) -> PassKReport:
        return PassKReport(self.k, tuple(s for s in self.scenarios if tag in s.tags))

    def metrics(self, prefix: str) -> dict[str, float]:
        """`<prefix>.pass^k` and `<prefix>.pass@k` (only what was measured)."""
        out: dict[str, float] = {}
        if (hat := self.pass_hat_k) is not None:
            out[f"{prefix}.pass^{self.k}"] = hat
        if (at := self.pass_at_k) is not None:
            out[f"{prefix}.pass@{self.k}"] = at
        return out


@dataclass
class PassKRun[V: Graded]:
    report: PassKReport
    verdicts: dict[str, list[V]] = field(default_factory=dict)


async def run_pass_k[S, V: Graded](
    scenarios: Sequence[S],
    trial: Callable[[S, int], Awaitable[V]],
    *,
    k: int,
    key: Callable[[S], str],
    tags: Callable[[S], frozenset[str]] = lambda _: frozenset(),
) -> PassKRun[V]:
    """Run every scenario `k` times (`trial(scenario, attempt)`, attempt 0..k-1) and grade."""
    if k < 1:
        raise ValueError("k must be at least 1")
    names = [key(s) for s in scenarios]
    if len(set(names)) != len(names):
        raise ValueError("scenario keys must be unique")
    results: list[ScenarioTrials] = []
    verdicts: dict[str, list[V]] = {}
    for scenario, name in zip(scenarios, names, strict=True):
        runs = [await trial(scenario, attempt) for attempt in range(k)]
        verdicts[name] = runs
        results.append(ScenarioTrials(name, tuple(v.passed for v in runs), tags(scenario)))
    return PassKRun(PassKReport(k, tuple(results)), verdicts)
