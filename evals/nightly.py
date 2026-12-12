"""`make evals-nightly`: run the eval suites and write `evals/results/latest.json` (plan §7).

    uv run python -m evals.nightly                   # what CI's nightly job runs
    uv run python -m evals.nightly --no-real-models  # deterministic suites only, never a model
    uv run python -m evals.nightly --suite intake    # one suite (repeatable)

Every suite `evals/gates.yaml` gates gets a record, plus the deterministic harness suite:

- a **real-model** suite (L1 golden sets, L2 desk simulations, L4 red team) runs only when model
  families with API keys number at least two (`evals/families.py`); otherwise, or with
  `--no-real-models`, it is recorded `not_run` with the reason, and no test of it starts;
- a suite not built yet is recorded `not_run` with the wave that builds it;
- a suite whose judge would share the generator's family is refused before it runs (`error`);
- a suite that ran is `passed` (a test passed, none failed), `failed`, `error` (collection error,
  crash) or `not_run` (every test skipped). Its metrics are what its tests recorded through
  `evals.reporting.record_metrics`.

Each suite runs as its own pytest process (`-p evals.pytest_tally` counts outcomes). The file is
written atomically, then each job's gate is evaluated into it (`app.ai.evals.evaluate`). Exit
status: 1 when a suite failed or errored, else 0 ("not run" is not a failure of the run itself;
it blocks switching jobs on instead).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.ai.evals.evaluate import evaluate_all
from app.ai.evals.gates import EvalLevel, GatesFile, load_gates
from app.ai.evals.results import (
    REQUIRED_FAMILIES,
    EvalResults,
    FamiliesInfo,
    ResultsFileError,
    SuiteRecord,
    SuiteStatus,
    Tally,
    dump_results,
    load_results,
)
from app.ai.router.config import get_router_config
from app.core import clock
from evals.families import live_families, missing_families_reason, real_models_allowed
from evals.judges import SameFamilyJudgeError, check_judge
from evals.reporting import METRICS_ENV, ROOT, read_metrics

GATES_FILE = ROOT / "evals" / "gates.yaml"
RESULTS_FILE = ROOT / "evals" / "results" / "latest.json"
# The suite the harness's own deterministic tests form (L0, fakes only).
HARNESS = "harness"


@dataclass(frozen=True)
class SuiteSpec:
    name: str
    level: EvalLevel
    real_models: bool
    # pytest targets; empty when the suite isn't built yet (`planned` says by whom).
    targets: tuple[str, ...] = ()
    marker: str | None = None
    planned: str | None = None
    # (judge task, generator model): checked with the families that have keys before running.
    judge: tuple[str, str] | None = None
    trials: int | None = None


SUITES: tuple[SuiteSpec, ...] = (
    SuiteSpec(HARNESS, EvalLevel.L0, False, ("tests/evals",)),
    SuiteSpec("extraction", EvalLevel.L1, True, ("evals/suites/extraction",), "eval"),
    # The LC clause review suite (#200) has its own entry below.
    SuiteSpec("check", EvalLevel.L1, True, ("evals/suites/check/test_check_eval.py",), "eval"),
    SuiteSpec("intake", EvalLevel.L1, True, ("evals/suites/intake",), "eval"),
    SuiteSpec("injection", EvalLevel.L4, True, ("evals/suites/injection",), "eval"),
    SuiteSpec(
        "requirements", EvalLevel.L1, True,
        planned="RFQ analysis golden set (300 RFQs) is not built yet",
    ),
    *(
        SuiteSpec(
            f"desks/{desk}", EvalLevel.L2, True, trials=5,
            planned=f"the {desk} desk arrives in AG2; the L0 scenario desk runs in make check",
        )
        for desk in ("documentation", "logistics", "collections", "sales")
    ),
    SuiteSpec("form_drafts", EvalLevel.L1, True, ("evals/suites/form_drafts",), "eval"),
    # --- #683 template sample evals: graded offline from the committed recording by the replay
    # gate in CI (tests/evals/test_template_sample_replay.py), which skips until the route switches.
    SuiteSpec(
        "template_sample", EvalLevel.L1, True,
        planned="graded from the committed recording once template_from_sample switches to the "
        "low-cost tier (evals/suites/template_sample; the owner records it)",
    ),
    # --- end #683
    SuiteSpec("report_questions", EvalLevel.L1, True, ("evals/suites/report_questions",), "eval"),
    SuiteSpec("translation", EvalLevel.L1, True, planned="multilingual drafts arrive in AG3"),
    SuiteSpec("voice", EvalLevel.L1, True, planned="voice notes arrive in AG3"),
    SuiteSpec("lc_clauses", EvalLevel.L1, True, ("evals/suites/check/lc_clauses",), "eval"),
    SuiteSpec("classification", EvalLevel.L1, True, ("evals/suites/classification",), "eval"),
    SuiteSpec("screening", EvalLevel.L1, True, planned="screening explanations arrive in AG5"),
    SuiteSpec("bank_matching", EvalLevel.L1, True, planned="bank line matching arrives in AG5"),
    SuiteSpec("regwatch", EvalLevel.L1, True, planned="regulatory watch arrives in AG6"),
    SuiteSpec(
        "skills", EvalLevel.L1, True,
        planned="skill suites run per skill version in the app (ADR 0062); the nightly set "
        "arrives with the owner WhatsApp skill in AG3",
    ),
    SuiteSpec(
        "onboarding", EvalLevel.L1, True,
        planned="replay gate in tests/evals over hand-made recordings (#691); not recorded yet",
    ),
)  # fmt: skip


@dataclass(frozen=True)
class RunOutcome:
    exit_status: int
    tally: Tally


type Runner = Callable[[SuiteSpec, Path], RunOutcome]


def _slug(name: str) -> str:
    return name.replace("/", "__")


def run_pytest(spec: SuiteSpec, metrics: Path) -> RunOutcome:
    """One suite in its own pytest process; its outcome counts and recorded metrics."""
    tally_file = metrics / f"{_slug(spec.name)}.tally.json"
    command = [sys.executable, "-m", "pytest", *spec.targets, "-q", "-p", "evals.pytest_tally"]
    command += [f"--eval-tally={tally_file}"]
    if spec.marker:
        command += ["-m", spec.marker]
    env = {**os.environ, METRICS_ENV: str(metrics)}
    # The command is built from this module's constants, never from input.
    done = subprocess.run(command, cwd=ROOT, env=env, check=False)  # noqa: S603
    if not tally_file.exists():
        return RunOutcome(done.returncode, Tally())
    data = json.loads(tally_file.read_text("utf-8"))
    tally = Tally(
        passed=int(data["passed"]),
        failed=int(data["failed"]),
        skipped=int(data["skipped"]),
        errors=int(data["errors"]),
    )
    return RunOutcome(int(data.get("exit_status", done.returncode)), tally)


def _derived(
    name: str, metrics: dict[str, float], previous: EvalResults | None
) -> dict[str, float]:
    """Metrics computed against the previous record: the extraction coverage drop, in points
    (0 when there is no earlier coverage to drop from)."""
    if name != "extraction" or "coverage" not in metrics:
        return metrics
    before = previous.suite(name) if previous else None
    earlier = before.metrics.get("coverage") if before else None
    drop = max(0.0, (earlier - metrics["coverage"]) * 100) if earlier is not None else 0.0
    return {**metrics, "coverage_drop_points": round(drop, 4)}


def _record(
    spec: SuiteSpec,
    jobs: tuple[str, ...],
    status: SuiteStatus,
    *,
    reason: str | None = None,
    tests: Tally | None = None,
    metrics: dict[str, float] | None = None,
    families: tuple[str, ...] = (),
    started: datetime | None = None,
    finished: datetime | None = None,
    trials: int | None = None,
) -> SuiteRecord:
    return SuiteRecord(
        suite=spec.name,
        level=spec.level,
        jobs=jobs,
        real_models=spec.real_models,
        status=status,
        reason=reason,
        started_at=started,
        finished_at=finished,
        tests=tests or Tally(),
        metrics=metrics or {},
        families=families,
        trials=trials,
    )


def run_suite(
    spec: SuiteSpec,
    *,
    jobs: tuple[str, ...],
    families: Collection[str],
    allow_real: bool,
    runner: Runner,
    metrics: Path,
    previous: EvalResults | None,
) -> SuiteRecord:
    not_run = SuiteStatus.NOT_RUN
    if spec.planned is not None or not spec.targets:
        return _record(spec, jobs, not_run, reason=spec.planned or "no suite")
    if spec.real_models and not allow_real:
        reason = "real-model suites disabled for this run (--no-real-models)"
        return _record(spec, jobs, not_run, reason=reason)
    if spec.real_models and not real_models_allowed(families):
        return _record(spec, jobs, not_run, reason=missing_families_reason(families))
    if spec.judge is not None:
        task, generator = spec.judge
        try:
            check_judge(get_router_config(), task, generator, available=families)
        except SameFamilyJudgeError as exc:
            return _record(spec, jobs, SuiteStatus.ERROR, reason=str(exc)[:500])
    started = clock.now()
    outcome = runner(spec, metrics)
    finished = clock.now()
    tally = outcome.tally
    used = tuple(sorted(families)) if spec.real_models else ()
    if tally.failed:
        found, trials = read_metrics(metrics, spec.name)
        return _record(
            spec, jobs, SuiteStatus.FAILED, tests=tally, families=used, started=started,
            finished=finished, metrics=_derived(spec.name, found, previous),
            trials=trials or spec.trials,
        )  # fmt: skip
    if tally.errors or outcome.exit_status not in (0, 5):
        return _record(
            spec, jobs, SuiteStatus.ERROR, tests=tally, started=started, finished=finished,
            reason=f"pytest exited {outcome.exit_status} with {tally.errors} error(s)",
        )  # fmt: skip
    if tally.passed == 0:
        reason = "every test was skipped" if tally.skipped else "no test was collected"
        return _record(
            spec, jobs, not_run, reason=reason, tests=Tally(skipped=tally.skipped),
            started=started, finished=finished,
        )  # fmt: skip
    found, trials = read_metrics(metrics, spec.name)
    return _record(
        spec, jobs, SuiteStatus.PASSED, tests=tally, families=used, started=started,
        finished=finished, metrics=_derived(spec.name, found, previous),
        trials=trials or spec.trials,
    )  # fmt: skip


def run_nightly(
    specs: Sequence[SuiteSpec],
    gates: GatesFile,
    *,
    families: Collection[str],
    allow_real: bool,
    runner: Runner,
    metrics: Path,
    now: datetime,
    previous: EvalResults | None = None,
    git_sha: str | None = None,
    only: Collection[str] = (),
) -> EvalResults:
    gated = set(gates.suite_names())
    known = {s.name for s in specs}
    if missing := gated - known:
        raise ValueError(f"gated suites with no entry in the nightly registry: {sorted(missing)}")
    records: list[SuiteRecord] = []
    for spec in specs:
        if only and spec.name not in only:
            kept = previous.suite(spec.name) if previous else None
            if kept is not None:
                records.append(kept)
            continue
        jobs = gates.jobs_for(spec.name) if spec.name in gated else ()
        if spec.name in gated and gates.level_of(spec.name) is not spec.level:
            raise ValueError(f"suite {spec.name}: registry level {spec.level} != gates.yaml")
        records.append(
            run_suite(
                spec,
                jobs=jobs,
                families=families,
                allow_real=allow_real,
                runner=runner,
                metrics=metrics,
                previous=previous,
            )
        )
    enough = real_models_allowed(families)
    results = EvalResults(
        generated_at=now,
        git_sha=git_sha,
        families=FamiliesInfo(
            available=tuple(sorted(families)),
            required=REQUIRED_FAMILIES,
            real_models=enough and allow_real,
            reason=None
            if enough and allow_real
            else (
                missing_families_reason(families) if not enough else "disabled (--no-real-models)"
            ),
        ),
        suites=tuple(records),
    )
    return results.model_copy(update={"gates": evaluate_all(gates, results)})


def write_results(path: Path, results: EvalResults) -> None:
    """Atomically: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(dump_results(results), "utf-8")
    tmp.replace(path)


def git_sha() -> str | None:
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - git from PATH, fixed arguments
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    sha = done.stdout.strip()
    return sha if done.returncode == 0 and sha else None


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - CLI
    parser = argparse.ArgumentParser(description="Run the eval suites; write latest.json.")
    parser.add_argument("--out", type=Path, default=RESULTS_FILE)
    parser.add_argument("--gates", type=Path, default=GATES_FILE)
    parser.add_argument("--no-real-models", action="store_true")
    parser.add_argument("--suite", action="append", default=[])
    args = parser.parse_args(argv)
    gates = load_gates(args.gates)
    try:
        previous = load_results(args.out)
    except ResultsFileError as exc:
        print(f"ignoring an unreadable previous file: {exc}", file=sys.stderr)  # noqa: T201
        previous = None
    now = clock.now()
    metrics = ROOT / ".scratch" / "evals" / "metrics" / now.strftime("%Y%m%dT%H%M%SZ")
    metrics.mkdir(parents=True, exist_ok=True)
    results = run_nightly(
        SUITES,
        gates,
        families=live_families(),
        allow_real=not args.no_real_models,
        runner=run_pytest,
        metrics=metrics,
        now=now,
        previous=previous,
        git_sha=git_sha(),
        only=set(args.suite),
    )
    write_results(args.out, results)
    for r in results.suites:
        note = f" ({r.reason})" if r.reason else ""
        print(f"{r.suite:22} {r.level.value} {r.status.value}{note}")  # noqa: T201
    for job, g in results.gates.items():
        print(f"gate {job:28} {g.status.value}")  # noqa: T201
    bad = {SuiteStatus.FAILED, SuiteStatus.ERROR}
    return 1 if any(r.status in bad for r in results.suites) else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
