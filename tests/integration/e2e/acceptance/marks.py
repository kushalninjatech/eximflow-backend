"""Per-case step marks: how a home country says a step is correctly not required there, or that
it waits on a known gap.

- `not_required(reason)`: the country has no equivalent of the step (no export-proceeds regime,
  no incentive to claim). The step still runs, in its "not required" form, and asserts that the
  pack says so: the screens refuse, nothing is pending, the journey carries on. Only steps that
  define such a form accept it (`NOT_REQUIRED_STEPS` in the acceptance test).
- `xfail(gap_id)`: the step should pass for the country but waits on work in flight. It becomes
  `pytest.mark.xfail(strict=True, reason=gap_id)` for that case only, so it fails the run the
  moment the gap closes and the mark must come off.

A step is named by the prefix of its test function: `test_step_11_irm_…` is `step_11`,
`test_step_02b_import_…` is `step_02b`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tests.integration.e2e.acceptance.case import PackCase

STEP = re.compile(r"step_\d{2}[a-z]?")
_STEP_OF_TEST = re.compile(r"test_(step_\d{2}[a-z]?)_")


@dataclass(frozen=True)
class NotRequired:
    """The step has no equivalent in this country; `reason` says why (shown in the README)."""

    reason: str


@dataclass(frozen=True)
class XFail:
    """The step waits on a gap: `gap_id` names it (e.g. `E07-HK-3: TDEC deadline`)."""

    gap_id: str


type Mark = NotRequired | XFail


def not_required(reason: str) -> NotRequired:
    if not reason.strip():
        raise ValueError("not_required needs a reason")
    return NotRequired(reason)


def xfail(gap_id: str) -> XFail:
    if not gap_id.strip():
        raise ValueError("xfail needs the gap's id")
    return XFail(gap_id)


def step_of(test_name: str) -> str:
    """`test_step_11_irm_…` -> `step_11`."""
    found = _STEP_OF_TEST.match(test_name)
    if found is None:
        raise ValueError(f"{test_name} is not a step (test_step_NN_…)")
    return found.group(1)


def pytest_marks(case: PackCase, step: str) -> tuple[pytest.MarkDecorator, ...]:
    """The pytest marks one case puts on one step: a strict xfail for a gap, nothing otherwise
    (a not-required step runs and asserts its not-required form)."""
    mark = case.step_marks.get(step)
    if isinstance(mark, XFail):
        return (pytest.mark.xfail(reason=mark.gap_id, strict=True),)
    return ()


def is_not_required(case: PackCase, step: str) -> bool:
    return isinstance(case.step_marks.get(step), NotRequired)


def check_step_marks(
    cases: Iterable[PackCase],
    steps: Iterable[str],
    not_required_steps: Mapping[str, Callable[[PackCase], bool]],
) -> None:
    """Every mark names a step that exists; `not_required` only where the step has that form,
    and exactly when the case's facts say the step has nothing to do (the predicate)."""
    known = set(steps)
    problems: list[str] = []
    for case in cases:
        for step, mark in case.step_marks.items():
            if step not in known:
                problems.append(f"{case.code}: no step {step!r} (steps: {sorted(known)})")
            elif isinstance(mark, NotRequired) and step not in not_required_steps:
                problems.append(f"{case.code}: {step} has no not-required form; use xfail(gap)")
        for step, has_nothing_to_do in not_required_steps.items():
            if is_not_required(case, step) != has_nothing_to_do(case):
                problems.append(
                    f"{case.code}: {step} is not required exactly when the case's facts say so"
                    f" (marked: {is_not_required(case, step)},"
                    f" facts: {has_nothing_to_do(case)})"
                )
    if problems:
        raise ValueError("; ".join(problems))
