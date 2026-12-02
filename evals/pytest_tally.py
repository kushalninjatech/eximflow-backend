"""A pytest plugin that counts outcomes for the nightly run: `-p evals.pytest_tally
--eval-tally=<file>` writes `{"passed", "failed", "skipped", "errors", "exit_status"}` there when
the session ends. Setup or teardown failures count as errors; a skip anywhere counts as skipped.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

OPTION = "--eval-tally"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(OPTION, default=None, help="write test outcome counts to this JSON file")


class TallyPlugin:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.skipped:
            self.counts["skipped"] += 1
        elif report.when == "call":
            self.counts["passed" if report.passed else "failed"] += 1
        elif report.failed:
            self.counts["errors"] += 1

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.counts["errors"] += 1

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({**self.counts, "exit_status": int(exitstatus)}, indent=2) + "\n", "utf-8"
        )


def pytest_configure(config: pytest.Config) -> None:
    target = config.getoption(OPTION)
    if target:
        config.pluginmanager.register(TallyPlugin(Path(str(target))), "eval-tally")
