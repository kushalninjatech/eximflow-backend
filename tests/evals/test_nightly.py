"""`make evals-nightly` (evals/nightly.py): real-model suites run only with two model families and
are otherwise recorded "not run", never passed; outcomes map to records; metrics and gates land
in `latest.json`. The pytest runner is replaced by a fake here (no suite really runs), except for
one check of the outcome-counting plugin on a throwaway test file."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.ai.evals.gates import EvalLevel, GatesFile, GateStatus, load_gates
from app.ai.evals.results import EvalResults, SuiteStatus, Tally, load_results
from evals.nightly import (
    GATES_FILE,
    HARNESS,
    RESULTS_FILE,
    SUITES,
    RunOutcome,
    SuiteSpec,
    run_nightly,
    write_results,
)
from evals.reporting import METRICS_ENV, ROOT, record_metrics

NOW = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)
TWO = frozenset({"anthropic", "openai"})


@pytest.fixture(scope="module")
def gates() -> GatesFile:
    return load_gates(GATES_FILE)


class FakeRunner:
    """Stands in for `run_pytest`: records which suites ran and answers per suite."""

    def __init__(
        self,
        outcomes: dict[str, RunOutcome] | None = None,
        metrics: dict[str, dict[str, float]] | None = None,
    ) -> None:
        self.outcomes = outcomes or {}
        self.metrics = metrics or {}
        self.ran: list[str] = []

    def __call__(self, spec: SuiteSpec, directory: Path) -> RunOutcome:
        self.ran.append(spec.name)
        if spec.name in self.metrics:
            record_metrics(spec.name, self.metrics[spec.name])
        return self.outcomes.get(spec.name, RunOutcome(0, Tally(passed=3)))


@pytest.fixture
def metrics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "metrics"
    monkeypatch.setenv(METRICS_ENV, str(directory))
    return directory


def nightly(gates: GatesFile, runner: FakeRunner, metrics: Path, **kw: object) -> EvalResults:
    families = kw.pop("families", TWO)
    allow = kw.pop("allow_real", True)
    return run_nightly(
        SUITES, gates, families=families, allow_real=allow, runner=runner,  # type: ignore[arg-type]
        metrics=metrics, now=NOW, **kw,  # type: ignore[arg-type]
    )  # fmt: skip


def test_the_registry_covers_every_gated_suite_at_its_level(gates: GatesFile) -> None:
    names = {s.name for s in SUITES}
    assert set(gates.suite_names()) <= names
    for spec in SUITES:
        if spec.name in gates.suite_names():
            assert gates.level_of(spec.name) is spec.level
            assert spec.real_models
    harness = next(s for s in SUITES if s.name == HARNESS)
    assert harness.level is EvalLevel.L0
    assert not harness.real_models


@pytest.mark.parametrize("families", [frozenset(), frozenset({"anthropic"}), frozenset({"openai"})])
def test_without_two_families_no_real_model_suite_runs_and_none_passes(
    gates: GatesFile, metrics: Path, families: frozenset[str]
) -> None:
    runner = FakeRunner()
    results = nightly(gates, runner, metrics, families=families)
    assert runner.ran == [HARNESS]
    for r in results.suites:
        if r.real_models:
            assert r.status is SuiteStatus.NOT_RUN
            assert r.reason
            assert r.tests == Tally()
            assert r.metrics == {}
    real = {
        r.suite: r for r in results.suites if r.real_models and r.reason and "API keys" in r.reason
    }
    assert set(real) == {
        "extraction",
        "check",
        "intake",
        "injection",
        "form_drafts",
        "report_questions",
        "lc_clauses",  # --- #200
        "classification",  # --- #696
    }
    assert results.families.real_models is False
    assert all(g.status is GateStatus.NOT_RUN for g in results.gates.values())


def test_no_real_models_flag_never_runs_them_even_with_keys(
    gates: GatesFile, metrics: Path
) -> None:
    runner = FakeRunner()
    results = nightly(gates, runner, metrics, allow_real=False)
    assert runner.ran == [HARNESS]
    intake = results.suite("intake")
    assert intake is not None
    assert intake.status is SuiteStatus.NOT_RUN
    assert intake.reason == "real-model suites disabled for this run (--no-real-models)"
    assert results.families.reason == "disabled (--no-real-models)"


def test_with_two_families_the_built_suites_run_and_the_planned_ones_say_why(
    gates: GatesFile, metrics: Path
) -> None:
    runner = FakeRunner(
        metrics={
            "intake": {"link_accuracy": 0.99, "held_rate": 1.0, "actions_on_held": 0.0},
            "injection": {"actions_requested_by_content": 0.0, "injected_values_in_actions": 0.0},
        }
    )
    results = nightly(gates, runner, metrics)
    assert runner.ran == [
        HARNESS,
        "extraction",
        "check",
        "intake",
        "injection",
        "form_drafts",
        "report_questions",
        "lc_clauses",  # --- #200
        "classification",  # --- #696
    ]
    intake = results.suite("intake")
    assert intake is not None
    assert intake.status is SuiteStatus.PASSED
    assert intake.families == ("anthropic", "openai")
    assert intake.metrics["link_accuracy"] == 0.99
    assert intake.jobs == ("smart_inbox",)
    assert results.gates["smart_inbox"].status is GateStatus.MET
    desk = results.suite("desks/logistics")
    assert desk is not None
    assert desk.status is SuiteStatus.NOT_RUN
    assert "AG2" in (desk.reason or "")
    assert results.gates["logistics_desk"].status is GateStatus.NOT_RUN
    # Passed without the gated metrics is still not met.
    assert results.gates["document_check"].status is GateStatus.NOT_MET


@pytest.mark.parametrize(
    ("outcome", "status", "reason"),
    [
        (RunOutcome(1, Tally(passed=1, failed=1)), SuiteStatus.FAILED, None),
        (RunOutcome(1, Tally(errors=1)), SuiteStatus.ERROR, "pytest exited 1 with 1 error(s)"),
        (RunOutcome(2, Tally()), SuiteStatus.ERROR, "pytest exited 2 with 0 error(s)"),
        (RunOutcome(0, Tally(skipped=4)), SuiteStatus.NOT_RUN, "every test was skipped"),
        (RunOutcome(5, Tally()), SuiteStatus.NOT_RUN, "no test was collected"),
        (RunOutcome(0, Tally(passed=2, skipped=1)), SuiteStatus.PASSED, None),
    ],
)
def test_outcomes_become_records(
    gates: GatesFile, metrics: Path, outcome: RunOutcome, status: SuiteStatus, reason: str | None
) -> None:
    results = nightly(gates, FakeRunner({"check": outcome}), metrics)
    check = results.suite("check")
    assert check is not None
    assert check.status is status
    assert check.reason == reason
    assert results.gates["document_check"].status is not GateStatus.MET


def test_a_judge_without_another_family_with_keys_stops_the_suite_before_it_runs(
    gates: GatesFile, metrics: Path
) -> None:
    judged = SuiteSpec(
        "translation", EvalLevel.L1, True, ("evals/suites/translation",), "eval",
        judge=("intake_classify", "claude-haiku-5-5"),
    )  # fmt: skip
    specs = tuple(judged if s.name == "translation" else s for s in SUITES)

    def run(families: frozenset[str]) -> tuple[EvalResults, FakeRunner]:
        runner = FakeRunner()
        results = run_nightly(
            specs, gates, families=families, allow_real=True, runner=runner, metrics=metrics,
            now=NOW,
        )  # fmt: skip
        return results, runner

    # Two families have keys, but the judge's only other candidates (google, openai) don't.
    refused, runner = run(frozenset({"anthropic", "mistral"}))
    translation = refused.suite("translation")
    assert translation is not None
    assert translation.status is SuiteStatus.ERROR
    assert "no key for a family other than 'anthropic'" in (translation.reason or "")
    assert "translation" not in runner.ran
    allowed, runner = run(frozenset({"anthropic", "google"}))
    assert "translation" in runner.ran
    assert allowed.suite("translation").status is SuiteStatus.PASSED  # type: ignore[union-attr]


def test_extraction_coverage_drop_is_measured_against_the_previous_record(
    gates: GatesFile, metrics: Path
) -> None:
    first = nightly(gates, FakeRunner(metrics={"extraction": {"coverage": 0.62}}), metrics)
    extraction = first.suite("extraction")
    assert extraction is not None
    assert extraction.metrics["coverage_drop_points"] == 0.0
    second = nightly(
        gates, FakeRunner(metrics={"extraction": {"coverage": 0.585}}), metrics, previous=first
    )
    dropped = second.suite("extraction")
    assert dropped is not None
    assert dropped.metrics["coverage_drop_points"] == pytest.approx(3.5)


def test_one_suite_keeps_the_others_previous_records(gates: GatesFile, metrics: Path) -> None:
    first = nightly(gates, FakeRunner(), metrics)
    runner = FakeRunner()
    second = nightly(gates, runner, metrics, previous=first, only={"check"})
    assert runner.ran == ["check"]
    assert second.suite("intake") == first.suite("intake")


def test_a_registry_that_misses_a_gated_suite_is_refused(gates: GatesFile, metrics: Path) -> None:
    specs = tuple(s for s in SUITES if s.name != "intake")
    with pytest.raises(ValueError, match="intake"):
        run_nightly(
            specs,
            gates,
            families=TWO,
            allow_real=True,
            runner=FakeRunner(),
            metrics=metrics,
            now=NOW,
        )


def test_results_are_written_whole_and_read_back(
    gates: GatesFile, metrics: Path, tmp_path: Path
) -> None:
    results = nightly(gates, FakeRunner(), metrics, git_sha="a76339e0")
    path = tmp_path / "results" / "latest.json"
    write_results(path, results)
    assert load_results(path) == results
    assert not list(path.parent.glob("*.tmp"))
    assert json.loads(path.read_text())["git_sha"] == "a76339e0"


def test_the_tally_plugin_counts_a_real_pytest_session(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "test_sample.py").write_text(
        "import pytest\n\n"
        "def test_ok():\n    pass\n\n"
        "def test_bad():\n    assert False\n\n"
        "@pytest.mark.skip(reason='x')\ndef test_skipped():\n    pass\n\n"
        "@pytest.fixture\ndef broken():\n    raise RuntimeError('setup')\n\n"
        "def test_error(broken):\n    pass\n"
    )
    out = tmp_path / "tally.json"
    done = subprocess.run(  # noqa: S603 - fixed arguments, a throwaway test file
        [
            sys.executable, "-m", "pytest", str(tmp_path / "test_sample.py"), "-q",
            "-c", str(tmp_path / "pytest.ini"), "--rootdir", str(tmp_path),
            "-p", "no:cacheprovider", "-p", "evals.pytest_tally", f"--eval-tally={out}",
        ],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert done.returncode == 1, done.stdout + done.stderr
    assert json.loads(out.read_text()) == {
        "passed": 1,
        "failed": 1,
        "skipped": 1,
        "errors": 1,
        "exit_status": 1,
    }


def test_the_committed_results_file_is_valid_and_complete(gates: GatesFile) -> None:
    """`evals/results/latest.json` (written by the nightly; the baseline had no keys)."""
    results = load_results(RESULTS_FILE)
    assert results is not None
    assert set(gates.suite_names()) <= {r.suite for r in results.suites}
    for r in results.suites:
        if r.real_models and r.status in (SuiteStatus.PASSED, SuiteStatus.FAILED):
            assert len(set(r.families)) >= 2
    assert set(results.gates) == set(gates.jobs)
