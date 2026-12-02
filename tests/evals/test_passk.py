"""pass^k arithmetic (τ-bench: all k trials succeed) and the runner that repeats scenarios."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import comb

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evals.passk import (
    PassKReport,
    ScenarioTrials,
    pass_at_k,
    pass_at_k_exact,
    pass_hat_k,
    pass_hat_k_exact,
    run_pass_k,
)


@pytest.mark.parametrize(
    ("n", "c", "k", "hat", "at"),
    [
        (5, 5, 5, Fraction(1), Fraction(1)),
        (5, 4, 5, Fraction(0), Fraction(1)),
        (5, 0, 5, Fraction(0), Fraction(0)),
        (10, 8, 5, Fraction(56, 252), Fraction(1)),  # C(8,5)/C(10,5); C(2,5) = 0
        (10, 2, 3, Fraction(0), Fraction(64, 120)),  # 1 - C(8,3)/C(10,3)
        (4, 3, 2, Fraction(3, 6), Fraction(1)),
        (8, 5, 1, Fraction(5, 8), Fraction(5, 8)),
    ],
)
def test_exact_values(n: int, c: int, k: int, hat: Fraction, at: Fraction) -> None:
    assert pass_hat_k_exact(n, c, k) == hat
    assert pass_at_k_exact(n, c, k) == at
    assert pass_hat_k(n, c, k) == float(hat)
    assert pass_at_k(n, c, k) == float(at)


@pytest.mark.parametrize(("n", "c", "k"), [(0, 0, 1), (3, 4, 1), (3, -1, 1), (3, 2, 0), (3, 2, 4)])
def test_impossible_inputs_are_refused(n: int, c: int, k: int) -> None:
    with pytest.raises(ValueError, match=r"trial|successes|k must"):
        pass_hat_k(n, c, k)
    with pytest.raises(ValueError, match=r"trial|successes|k must"):
        pass_at_k(n, c, k)


@given(st.integers(1, 30).flatmap(lambda n: st.tuples(st.just(n), st.integers(0, n))))
def test_pass_hat_falls_and_pass_at_rises_with_k(nc: tuple[int, int]) -> None:
    n, c = nc
    hats = [pass_hat_k_exact(n, c, k) for k in range(1, n + 1)]
    ats = [pass_at_k_exact(n, c, k) for k in range(1, n + 1)]
    assert all(0 <= h <= 1 for h in hats)
    assert hats == sorted(hats, reverse=True)
    assert ats == sorted(ats)
    assert all(h <= a for h, a in zip(hats, ats, strict=True))
    # k = 1 is the plain success rate; k = n is "all of them".
    assert hats[0] == ats[0] == Fraction(c, n)
    assert hats[-1] == (1 if c == n else 0)
    assert pass_hat_k_exact(n, c, 1) == Fraction(comb(c, 1), comb(n, 1))


def test_a_report_averages_scenarios_and_names_the_flaky_ones() -> None:
    report = PassKReport(
        5,
        (
            ScenarioTrials("steady", (True,) * 5, frozenset({"gate_row"})),
            ScenarioTrials("flaky", (True, True, False, True, True)),
            ScenarioTrials("broken", (False,) * 5, frozenset({"gate_row"})),
        ),
    )
    assert report.pass_hat_k == pytest.approx(1 / 3)
    assert report.pass_at_k == pytest.approx(2 / 3)
    assert report.flaky == ["flaky"]
    assert report.always_failed == ["broken"]
    gate = report.tagged("gate_row")
    assert [s.scenario for s in gate.scenarios] == ["steady", "broken"]
    assert gate.pass_hat_k == 0.5
    assert report.metrics("next_action_agreement") == {
        "next_action_agreement.pass^5": pytest.approx(1 / 3),
        "next_action_agreement.pass@5": pytest.approx(2 / 3),
    }


def test_an_empty_report_measured_nothing() -> None:
    empty = PassKReport(5)
    assert empty.pass_hat_k is None
    assert empty.pass_at_k is None
    assert empty.metrics("x") == {}


@dataclass(frozen=True)
class Verdict:
    passed: bool


async def test_the_runner_repeats_each_scenario_k_times_in_order() -> None:
    calls: list[tuple[str, int]] = []

    async def trial(name: str, attempt: int) -> Verdict:
        calls.append((name, attempt))
        return Verdict(not (name == "b" and attempt == 2))

    run = await run_pass_k(
        ["a", "b"], trial, k=3, key=lambda s: s, tags=lambda s: frozenset({s.upper()})
    )
    assert calls == [("a", 0), ("a", 1), ("a", 2), ("b", 0), ("b", 1), ("b", 2)]
    assert [s.outcomes for s in run.report.scenarios] == [(True,) * 3, (True, True, False)]
    assert run.report.pass_hat_k == 0.5
    assert run.report.pass_at_k == 1.0
    assert [v.passed for v in run.verdicts["b"]] == [True, True, False]
    assert run.report.tagged("B").flaky == ["b"]


async def test_the_runner_refuses_duplicate_keys_and_k_below_one() -> None:
    async def trial(name: str, attempt: int) -> Verdict:
        return Verdict(True)

    with pytest.raises(ValueError, match="unique"):
        await run_pass_k(["a", "a"], trial, k=1, key=lambda s: s)
    with pytest.raises(ValueError, match="at least 1"):
        await run_pass_k(["a"], trial, k=0, key=lambda s: s)
