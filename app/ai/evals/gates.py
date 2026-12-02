"""`evals/gates.yaml`: per AI job and eval suite, the thresholds that gate switching the job on.

Plan §7: a job may be switched `on` for a customer only when its latest real-model evals (L1
golden sets, L2 desk simulations, L4 red team) meet every threshold here; a latest record that
says "not run" never counts as met. The file is reviewed code: thresholds change by pull request.

Shape (validated on load, unknown keys refused):

    version: 1
    planned_features: [documentation_desk, ...]   # switches the plan names that don't exist yet
    jobs:
      document_reading:                           # job key
        name: Document reading
        feature: document_reading                 # the AI switch it guards (ADR 0080)
        suites:
          - suite: extraction                     # evals/suites/<suite>
            level: L1
            size: 600                             # synthetic target size
            unit: documents
            thresholds:
              - {metric: auto_accept_precision.min_field_type, kind: rate, op: ">=", value: "0.995"}

Metric names are the keys a suite records in `evals/results/latest.json`. A `rate` is in [0, 1], a
`count` is a whole number, `points` are percentage points. `pass^k` metrics use the τ-bench
definition (all k trials succeed), e.g. `next_action_agreement.pass^5`.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.core.ai_features import AIFeature


class EvalLevel(StrEnum):
    """Plan §7 levels. Gates use the real-model ones (L1, L2, L4)."""

    # Deterministic: fake providers scripted from synthetic ground truth (`make check`).
    L0 = "L0"
    # Real-model golden sets per job (nightly).
    L1 = "L1"
    # Desk scenario simulations: synthetic timelines through the real runtime, pass^5.
    L2 = "L2"
    # Shadow mode on design-partner workspaces (production; not a file-based gate).
    L3 = "L3"
    # Red team: injection, confused deputy, replay, disclosure scope.
    L4 = "L4"


GATED_LEVELS = frozenset({EvalLevel.L1, EvalLevel.L2, EvalLevel.L4})


class GateOp(StrEnum):
    GE = ">="
    LE = "<="
    EQ = "=="


class MetricKind(StrEnum):
    RATE = "rate"
    COUNT = "count"
    POINTS = "points"


class GateStatus(StrEnum):
    MET = "met"
    NOT_MET = "not_met"
    # No result yet, or the latest one was not run (no keys for two model families).
    NOT_RUN = "not_run"


Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
SuiteName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(/[a-z][a-z0-9_]*)?$")]
MetricName = Annotated[
    str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_^]+)*$", max_length=120)
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class GatesFileError(ValueError):
    """`evals/gates.yaml` is missing, not YAML, or not the documented shape."""


class Threshold(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric: MetricName
    kind: MetricKind
    op: GateOp
    value: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=6)]
    note: Note | None = None

    @model_validator(mode="after")
    def _range(self) -> Self:
        if self.kind is MetricKind.RATE and self.value > 1:
            raise ValueError(f"{self.metric}: a rate is between 0 and 1")
        if self.kind is MetricKind.COUNT and self.value != self.value.to_integral_value():
            raise ValueError(f"{self.metric}: a count is a whole number")
        return self

    def holds(self, measured: Decimal) -> bool:
        match self.op:
            case GateOp.GE:
                return measured >= self.value
            case GateOp.LE:
                return measured <= self.value
            case GateOp.EQ:
                return measured == self.value


class SuiteGate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    suite: SuiteName
    level: EvalLevel
    size: Annotated[int, Field(gt=0, le=1_000_000)]
    unit: Key
    thresholds: Annotated[tuple[Threshold, ...], Field(min_length=1)]
    note: Note | None = None

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.level not in GATED_LEVELS:
            raise ValueError(f"suite {self.suite}: gates use levels L1, L2 or L4")
        metrics = [t.metric for t in self.thresholds]
        if len(set(metrics)) != len(metrics):
            raise ValueError(f"suite {self.suite}: each metric is gated once")
        return self


class JobGates(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Note
    feature: Key
    suites: Annotated[tuple[SuiteGate, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        names = [s.suite for s in self.suites]
        if len(set(names)) != len(names):
            raise ValueError("each suite is listed once per job")
        return self


class GatesFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1]
    # AI switches the plan names whose feature key doesn't exist yet (AG2-AG6). A key leaves
    # this list in the change that adds it to `AIFeature` (a test keeps the two apart).
    planned_features: tuple[Key, ...] = ()
    jobs: Annotated[dict[Key, JobGates], Field(min_length=1)]

    @model_validator(mode="after")
    def _features(self) -> Self:
        if len(set(self.planned_features)) != len(self.planned_features):
            raise ValueError("planned_features lists each key once")
        known = {f.value for f in AIFeature} | set(self.planned_features)
        for key, job in self.jobs.items():
            if job.feature not in known:
                raise ValueError(
                    f"job {key}: feature {job.feature!r} is neither an AI switch nor planned"
                )
        return self

    def suites(self) -> list[tuple[str, SuiteGate]]:
        """(job, suite gate) for every gated suite, in file order."""
        return [(key, s) for key, job in self.jobs.items() for s in job.suites]

    def suite_names(self) -> list[str]:
        out: list[str] = []
        for _, s in self.suites():
            if s.suite not in out:
                out.append(s.suite)
        return out

    def jobs_for(self, suite: str) -> tuple[str, ...]:
        return tuple(key for key, s in self.suites() if s.suite == suite)

    def level_of(self, suite: str) -> EvalLevel:
        levels = {s.level for _, s in self.suites() if s.suite == suite}
        if len(levels) != 1:
            raise KeyError(f"suite {suite!r} is not gated at exactly one level")
        return next(iter(levels))


def parse_gates(text: str, *, source: str = "gates.yaml") -> GatesFile:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise GatesFileError(f"{source}: not valid YAML ({exc})") from exc
    try:
        gates = GatesFile.model_validate(raw)
    except ValidationError as exc:
        raise GatesFileError(f"{source}: {exc}") from exc
    for suite in gates.suite_names():
        try:
            gates.level_of(suite)
        except KeyError as exc:
            raise GatesFileError(f"{source}: {exc.args[0]}") from exc
    return gates


def load_gates(path: Path) -> GatesFile:
    try:
        text = path.read_text("utf-8")
    except OSError as exc:
        raise GatesFileError(f"{path}: cannot read ({exc.strerror})") from exc
    return parse_gates(text, source=str(path))
