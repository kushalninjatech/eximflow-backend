"""Join `evals/gates.yaml` with `evals/results/latest.json`: may this AI job be switched on?

A suite's gate is `not_run` when it has no record or its latest record is "not run"; `not_met`
when the run failed or errored, ran at another level than the gate's, or a gated metric is
missing or under its bar; `met` otherwise. A job is `met` only when every suite is; any
`not_met` suite makes it `not_met`; otherwise it is `not_run`.
"""

from __future__ import annotations

from decimal import Decimal

from app.ai.evals.gates import GatesFile, GateStatus, SuiteGate
from app.ai.evals.results import (
    EvalResults,
    JobGateStatus,
    SuiteGateStatus,
    SuiteStatus,
    ThresholdCheck,
)


def _suite_status(gate: SuiteGate, results: EvalResults | None) -> SuiteGateStatus:
    record = results.suite(gate.suite) if results is not None else None
    if record is None:
        return SuiteGateStatus(
            suite=gate.suite, level=gate.level, status=GateStatus.NOT_RUN, reason="no result"
        )
    if record.status is SuiteStatus.NOT_RUN:
        return SuiteGateStatus(
            suite=gate.suite, level=gate.level, status=GateStatus.NOT_RUN, reason=record.reason
        )
    if record.status is not SuiteStatus.PASSED:
        return SuiteGateStatus(
            suite=gate.suite,
            level=gate.level,
            status=GateStatus.NOT_MET,
            reason=f"latest run {record.status.value}",
        )
    if record.level is not gate.level:
        return SuiteGateStatus(
            suite=gate.suite,
            level=gate.level,
            status=GateStatus.NOT_MET,
            reason=f"recorded at {record.level.value}, gated at {gate.level.value}",
        )
    checks: list[ThresholdCheck] = []
    for t in gate.thresholds:
        measured = record.metrics.get(t.metric)
        holds = measured is not None and t.holds(Decimal(str(measured)))
        checks.append(
            ThresholdCheck(
                metric=t.metric, op=t.op.value, value=str(t.value), measured=measured, holds=holds
            )
        )
    missing = [c.metric for c in checks if c.measured is None]
    failing = [c.metric for c in checks if c.measured is not None and not c.holds]
    if missing or failing:
        parts = []
        if missing:
            parts.append("missing " + ", ".join(missing))
        if failing:
            parts.append("under the bar: " + ", ".join(failing))
        return SuiteGateStatus(
            suite=gate.suite,
            level=gate.level,
            status=GateStatus.NOT_MET,
            reason="; ".join(parts),
            checks=tuple(checks),
        )
    return SuiteGateStatus(
        suite=gate.suite, level=gate.level, status=GateStatus.MET, checks=tuple(checks)
    )


def evaluate_job(gates: GatesFile, results: EvalResults | None, job: str) -> JobGateStatus:
    spec = gates.jobs[job]
    suites = tuple(_suite_status(s, results) for s in spec.suites)
    statuses = {s.status for s in suites}
    if GateStatus.NOT_MET in statuses:
        status = GateStatus.NOT_MET
    elif GateStatus.NOT_RUN in statuses:
        status = GateStatus.NOT_RUN
    else:
        status = GateStatus.MET
    return JobGateStatus(job=job, feature=spec.feature, status=status, suites=suites)


def evaluate_all(gates: GatesFile, results: EvalResults | None) -> dict[str, JobGateStatus]:
    return {job: evaluate_job(gates, results, job) for job in gates.jobs}
