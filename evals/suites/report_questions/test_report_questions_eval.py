"""Live report-question eval (AG2.6, #601): real models through the real router, no database.

    uv run pytest evals/suites/report_questions -m eval

Costs money and needs keys for two model families; skipped otherwise. Bars (evals/gates.yaml, job
`report_questions`): exact report query >= 95% of the answerable questions, and every unsupported
question refused, over the 320 synthetic questions.
"""

from __future__ import annotations

from dataclasses import asdict

import pytest

from app.clients.llm.base import LLMProvider
from evals.conftest import write_report
from evals.reporting import record_metrics
from evals.suites.report_questions.metrics import MIN_EXACT
from evals.suites.report_questions.runner import build_router, run_questions
from evals.synth.report_questions import generate

pytestmark = pytest.mark.eval


async def test_live_models_meet_the_report_question_bars(
    providers: dict[str, LLMProvider],
) -> None:
    report = await run_questions(generate(), build_router(providers))
    print(report.summary())  # noqa: T201 - the eval's output is its report
    metrics = report.as_metrics()
    write_report(
        "report_questions",
        {"metrics": metrics, "results": [asdict(r) for r in report.results]},
    )
    record_metrics("report_questions", metrics)
    assert (report.exact_report_query or 0.0) >= MIN_EXACT, report.failures()
    assert report.unsupported_refused == 1.0, report.failures()
