"""`evals/results/latest.json`: what the latest nightly eval run measured (plan §7).

Written by `make evals-nightly` (`evals/nightly.py`); read by whatever decides whether a job may be
switched on (with `app.ai.evals.evaluate`). One record per suite:

- `passed`: tests ran and none failed. A real-model run needs keys for two model families.
- `failed`: a test failed (a metric under its bar is a failed assertion).
- `error`: the run itself broke (collection error, crash, refused configuration).
- `not_run`: nothing was measured, with the reason (no keys for two model families, no suite
  built yet, every test skipped). A "not run" record is never a pass: the schema refuses
  test counts or metrics on it, and `passed` without a test that passed.
"""

from __future__ import annotations

import json
import math
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.ai.evals.gates import EvalLevel, GateStatus, Key, MetricName, SuiteName

RESULTS_FORMAT: Final = "eximflow.eval_results.v1"
# A real-model run needs a generator family and another family for judges and second opinions.
REQUIRED_FAMILIES = 2

Family = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,31}$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ResultsFileError(ValueError):
    """`evals/results/latest.json` is not the documented shape."""


class SuiteStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    NOT_RUN = "not_run"


class Tally(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    passed: Annotated[int, Field(ge=0)] = 0
    failed: Annotated[int, Field(ge=0)] = 0
    skipped: Annotated[int, Field(ge=0)] = 0
    errors: Annotated[int, Field(ge=0)] = 0


class SuiteRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    suite: SuiteName
    level: EvalLevel
    jobs: tuple[Key, ...] = ()
    # Whether the suite calls real models (L1, L2 and L4 nightly variants) or fakes (L0).
    real_models: bool
    status: SuiteStatus
    reason: Reason | None = None
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    tests: Tally = Field(default_factory=Tally)
    # Metric name -> measured value (rates in [0, 1], counts, points), as gates.yaml names them.
    metrics: dict[MetricName, float] = Field(default_factory=dict)
    # Model families that had keys when it ran (empty for fakes and for "not run").
    families: tuple[Family, ...] = ()
    # Trials per scenario for pass^k metrics.
    trials: Annotated[int, Field(ge=1, le=100)] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        t = self.tests
        if any(not math.isfinite(v) for v in self.metrics.values()):
            raise ValueError(f"suite {self.suite}: metrics are finite numbers")
        match self.status:
            case SuiteStatus.PASSED:
                if t.passed == 0 or t.failed or t.errors:
                    raise ValueError(
                        f"suite {self.suite}: passed needs a passing test and no failure"
                    )
                if self.reason is not None:
                    raise ValueError(f"suite {self.suite}: a pass has no reason")
            case SuiteStatus.FAILED:
                if not (t.failed or t.errors or self.reason):
                    raise ValueError(f"suite {self.suite}: failed needs a failure or a reason")
            case SuiteStatus.ERROR:
                if self.reason is None:
                    raise ValueError(f"suite {self.suite}: an error needs a reason")
            case SuiteStatus.NOT_RUN:
                if self.reason is None:
                    raise ValueError(f"suite {self.suite}: not run needs a reason")
                if t.passed or t.failed or t.errors or self.metrics:
                    raise ValueError(f"suite {self.suite}: not run measured nothing")
        if (
            self.real_models
            and self.status in (SuiteStatus.PASSED, SuiteStatus.FAILED)
            and len(set(self.families)) < REQUIRED_FAMILIES
        ):
            raise ValueError(
                f"suite {self.suite}: a real-model run needs keys for {REQUIRED_FAMILIES} families"
            )
        return self


class FamiliesInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Model families with an API key configured when the run started.
    available: tuple[Family, ...] = ()
    required: Annotated[int, Field(ge=1)] = REQUIRED_FAMILIES
    real_models: bool
    reason: Reason | None = None


class ThresholdCheck(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric: MetricName
    op: str
    value: str
    measured: float | None
    holds: bool


class SuiteGateStatus(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    suite: SuiteName
    level: EvalLevel
    status: GateStatus
    reason: Reason | None = None
    checks: tuple[ThresholdCheck, ...] = ()


class JobGateStatus(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job: Key
    feature: Key
    status: GateStatus
    suites: tuple[SuiteGateStatus, ...]

    @property
    def met(self) -> bool:
        return self.status is GateStatus.MET


class EvalResults(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    format: Literal["eximflow.eval_results.v1"] = RESULTS_FORMAT
    generated_at: AwareDatetime
    git_sha: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{7,40}$")] | None = None
    families: FamiliesInfo
    suites: tuple[SuiteRecord, ...]
    gates: dict[Key, JobGateStatus] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        names = [s.suite for s in self.suites]
        if len(set(names)) != len(names):
            raise ValueError("each suite has one record")
        return self

    def suite(self, name: str) -> SuiteRecord | None:
        return next((s for s in self.suites if s.suite == name), None)


def parse_results(text: str, *, source: str = "latest.json") -> EvalResults:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ResultsFileError(f"{source}: not valid JSON ({exc.msg})") from exc
    try:
        return EvalResults.model_validate(raw)
    except ValidationError as exc:
        raise ResultsFileError(f"{source}: {exc}") from exc


def load_results(path: Path) -> EvalResults | None:
    """The recorded results, or None when no run has written the file yet."""
    if not path.exists():
        return None
    return parse_results(path.read_text("utf-8"), source=str(path))


def dump_results(results: EvalResults) -> str:
    """Stable JSON (two-space indent, trailing newline) for the committed file."""
    return json.dumps(results.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
