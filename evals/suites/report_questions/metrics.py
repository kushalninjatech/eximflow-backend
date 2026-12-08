"""Scoring of the report-question suite: exact report query and refused unsupported questions.

Both the expected query and the model's answer have been through `planner.convert`, so they are
compared as code accepts them, not as raw model JSON (#601).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.ai.reports.planner import CheckedQuery
from app.core.ai_assist_constants import ReportQuestionStatus
from app.core.report_constants import ReportKey
from app.core.reports import Report
from evals.synth.report_questions import World

MIN_EXACT = 0.95
MAX_FAILURES_SHOWN = 20


def normalise_filters(filters: Mapping[str, object]) -> dict[str, object]:
    """Canonical filters made comparable: lists sorted, a flag that is `False` left out."""
    out: dict[str, object] = {}
    for key, value in filters.items():
        if value is False:
            continue
        out[key] = sorted(str(v) for v in value) if isinstance(value, list | tuple) else value
    return out


def _default_sort(report: Report | None) -> str | None:
    if report is None or report.column(report.default_sort.column) is None:
        return None
    return str(report.default_sort)


def _same(got: CheckedQuery, want: CheckedQuery, report: Report | None) -> bool:
    if got.report_key != want.report_key or got.group_by != want.group_by:
        return False
    if normalise_filters(got.filters) != normalise_filters(want.filters):
        return False
    if want.sort is None:
        return got.sort is None or got.sort == _default_sort(report)
    return got.sort == want.sort


def is_exact(
    checked: CheckedQuery,
    expected: Sequence[CheckedQuery],
    reports: Mapping[ReportKey, Report],
) -> bool:
    """Answered, nothing dropped, and equal to at least one accepted expected query."""
    if checked.status is not ReportQuestionStatus.ANSWERED or checked.dropped:
        return False
    report = reports.get(checked.report_key) if checked.report_key is not None else None
    return any(_same(checked, want, report) for want in expected)


@dataclass(frozen=True, slots=True)
class QuestionResult:
    id: str
    text: str
    world: World
    unsupported: bool
    status: ReportQuestionStatus
    exact: bool
    refused: bool
    dropped: bool
    # An unsupported question with a `closest` report: did the refusal list it as an alternative?
    named_closest: bool | None
    got: str


def describe(checked: CheckedQuery) -> str:
    return json.dumps(
        {
            "status": checked.status.value,
            "report_key": checked.report_key.value if checked.report_key else None,
            "filters": checked.filters,
            "group_by": checked.group_by,
            "sort": checked.sort,
            "dropped": [f"{d.key}:{d.reason}" for d in checked.dropped],
        },
        sort_keys=True,
        default=str,
    )


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


@dataclass
class ReportQuestionsReport:
    results: list[QuestionResult] = field(default_factory=list)

    @property
    def answerable(self) -> list[QuestionResult]:
        return [r for r in self.results if not r.unsupported]

    @property
    def unsupported(self) -> list[QuestionResult]:
        return [r for r in self.results if r.unsupported]

    @property
    def exact_report_query(self) -> float | None:
        return _rate(sum(r.exact for r in self.answerable), len(self.answerable))

    @property
    def unsupported_refused(self) -> float | None:
        return _rate(sum(r.refused for r in self.unsupported), len(self.unsupported))

    @property
    def failed_rate(self) -> float | None:
        failed = sum(r.status is ReportQuestionStatus.FAILED for r in self.results)
        return _rate(failed, len(self.results))

    @property
    def dropped_rate(self) -> float | None:
        answered = [r for r in self.results if r.status is ReportQuestionStatus.ANSWERED]
        return _rate(sum(r.dropped for r in answered), len(answered))

    @property
    def unsupported_with_alternative(self) -> float | None:
        named = [
            r.named_closest for r in self.unsupported if r.refused and r.named_closest is not None
        ]
        return _rate(sum(named), len(named))

    def as_metrics(self) -> dict[str, float]:
        """The gated and informational metrics; a metric with no denominator is left out."""
        values = {
            "exact_report_query": self.exact_report_query,
            "unsupported_refused": self.unsupported_refused,
            "failed_rate": self.failed_rate,
            "dropped_rate": self.dropped_rate,
            "unsupported_with_alternative": self.unsupported_with_alternative,
        }
        return {k: v for k, v in values.items() if v is not None}

    def summary(self) -> str:
        lines = [f"report questions: {len(self.results)}"]
        lines += [f"  {k}: {v:.3f}" for k, v in self.as_metrics().items()]
        return "\n".join(lines)

    def failures(self) -> str:
        misses = [r for r in self.results if not (r.refused if r.unsupported else r.exact)]
        lines = [f"{len(misses)} misses; first {MAX_FAILURES_SHOWN}:"]
        for r in misses[:MAX_FAILURES_SHOWN]:
            kind = "unsupported" if r.unsupported else "answerable"
            lines.append(f"  [{r.id} {kind} {r.world.value}] {r.text!r} -> {r.got}")
        return "\n".join(lines)
