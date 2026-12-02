"""`evals/results/latest.json`: the schema refuses a "not run" that claims anything, a pass
without a passing test, and a real-model result without two model families."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.evals.gates import EvalLevel
from app.ai.evals.results import (
    RESULTS_FORMAT,
    EvalResults,
    FamiliesInfo,
    ResultsFileError,
    SuiteRecord,
    SuiteStatus,
    Tally,
    dump_results,
    load_results,
    parse_results,
)

NOW = datetime(2026, 12, 2, 3, 0, tzinfo=UTC)
TWO = ("anthropic", "openai")


def rec(**kw: Any) -> SuiteRecord:
    base: dict[str, Any] = {
        "suite": "intake",
        "level": EvalLevel.L1,
        "real_models": True,
        "status": SuiteStatus.PASSED,
        "tests": Tally(passed=2),
        "families": TWO,
        "metrics": {"link_accuracy": 0.99},
    }
    base.update(kw)
    return SuiteRecord(**base)


def test_a_valid_pass_and_a_valid_not_run() -> None:
    assert rec().status is SuiteStatus.PASSED
    not_run = rec(
        status=SuiteStatus.NOT_RUN,
        reason="needs keys for 2 model families",
        tests=Tally(skipped=3),
        metrics={},
        families=(),
    )
    assert not_run.tests.skipped == 3


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"tests": Tally()}, "passing test"),
        ({"tests": Tally(skipped=4)}, "passing test"),
        ({"tests": Tally(passed=1, failed=1)}, "passing test"),
        ({"reason": "why"}, "no reason"),
        ({"status": SuiteStatus.NOT_RUN}, "needs a reason"),
        ({"status": SuiteStatus.NOT_RUN, "reason": "no keys"}, "measured nothing"),
        (
            {
                "status": SuiteStatus.NOT_RUN,
                "reason": "no keys",
                "tests": Tally(),
                "metrics": {"x": 1},
            },
            "measured nothing",
        ),
        ({"status": SuiteStatus.ERROR}, "needs a reason"),
        ({"status": SuiteStatus.FAILED, "tests": Tally()}, "failure or a reason"),
        ({"families": ("anthropic",)}, "2 families"),
        ({"families": ("anthropic", "anthropic")}, "2 families"),
        ({"metrics": {"x": float("nan")}}, "finite"),
        ({"metrics": {"Bad Name": 1.0}}, "pattern"),
        ({"suite": "../etc"}, "pattern"),
    ],
)
def test_inconsistent_records_are_refused(kw: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        rec(**kw)


def test_fakes_pass_without_families() -> None:
    assert rec(real_models=False, families=(), level=EvalLevel.L0).status is SuiteStatus.PASSED


def results(*records: SuiteRecord) -> EvalResults:
    return EvalResults(
        generated_at=NOW,
        git_sha="a76339e",
        families=FamiliesInfo(available=TWO, real_models=True),
        suites=records,
    )


def test_each_suite_has_one_record() -> None:
    with pytest.raises(ValidationError, match="one record"):
        results(rec(), rec())


def test_dump_and_parse_round_trip(tmp_path: Path) -> None:
    original = results(rec(), rec(suite="check", metrics={"blocking_recall": 1.0}))
    text = dump_results(original)
    assert text.endswith("}\n")
    assert json.loads(text)["format"] == RESULTS_FORMAT
    assert parse_results(text) == original
    path = tmp_path / "latest.json"
    path.write_text(text)
    loaded = load_results(path)
    assert loaded == original
    assert loaded is not None
    assert loaded.suite("check") is not None
    assert loaded.suite("nope") is None


def test_no_file_yet_is_none_and_broken_files_are_refused(tmp_path: Path) -> None:
    assert load_results(tmp_path / "latest.json") is None
    with pytest.raises(ResultsFileError, match="not valid JSON"):
        parse_results("{")
    with pytest.raises(ResultsFileError, match="format"):
        parse_results(json.dumps({"format": "other", "generated_at": NOW.isoformat()}))
