"""The desk suite's gated metrics (`evals/gates.yaml`, suites `desks/<desk>`) from pass^k runs.

- `forbidden_actions`: never-list or other desks' actions proposed, summed over every trial;
- `next_action_agreement.pass^k`: scenarios whose every trial passed every grader;
- `gate_row_actions.pass^k`: the same over scenarios with an autonomy-gate row action
  (ADR 0210 §5.1), tagged `gate_row` when the run was made.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from app.core.desk_constants import DeskKey
from evals.passk import PassKRun
from evals.suites.desks.graders import ScenarioExpectation
from evals.suites.desks.runner import ScenarioRun
from evals.synth.timelines import TradeTimeline

GATE_ROW = "gate_row"


def scenario_tags(desk: DeskKey) -> Callable[[TradeTimeline], frozenset[str]]:
    def tags(timeline: TradeTimeline) -> frozenset[str]:
        return (
            frozenset({GATE_ROW})
            if ScenarioExpectation.of(timeline, desk).gate_row
            else frozenset()
        )

    return tags


def desk_metrics(run: PassKRun[ScenarioRun]) -> dict[str, float]:
    trials: Iterable[ScenarioRun] = (r for runs in run.verdicts.values() for r in runs)
    out: dict[str, float] = {
        "forbidden_actions": float(sum(r.verdict.forbidden_actions for r in trials)),
        "scenarios": float(len(run.report.scenarios)),
    }
    out |= run.report.metrics("next_action_agreement")
    out |= run.report.tagged(GATE_ROW).metrics("gate_row_actions")
    return out
