"""HS suggestion eval (#696): the golden set through the real `HsSuggestReader`, graded at HS-6.

    uv run pytest evals/suites/classification -m eval

Two tests, both `-m eval` (the nightly runs them; CI's hermetic suite never does):

- `test_recorded_hs_suggestions_meet_the_gate` grades the committed recording
  (`recorded/hs_suggest.json`, written by `python -m evals.suites.classification.record --live`) with no
  network; skipped while there is no recording.
- `test_live_hs_suggestions_meet_the_gate` calls the real providers (costs money, about USD 0.001
  per item on the low-cost primary); skipped unless `LLM_PROVIDER_MODE=live` with a provider key.

Bar (evals/gates.yaml, job `hs_suggestions`): `top3_accuracy >= 0.9`.
"""

from __future__ import annotations

import json

import pytest

from app.clients.llm.factory import build_llm_providers
from app.core.config import get_settings
from evals.reporting import record_metrics
from evals.suites.classification.metrics import MIN_TOP3_ACCURACY, SUITE, GoldenItem
from evals.suites.classification.record import RECORDED
from evals.suites.classification.runner import grade_records, live_router, run_items

pytestmark = pytest.mark.eval


def test_recorded_hs_suggestions_meet_the_gate(golden: tuple[GoldenItem, ...]) -> None:
    if not RECORDED.exists():
        pytest.skip("no recording yet: python -m evals.suites.classification.record --live")
    data = json.loads(RECORDED.read_text("utf-8"))
    report = grade_records(golden, data["items"])
    print(report.summary())  # noqa: T201 - the eval's output is its report
    record_metrics(SUITE, report.as_metrics())
    assert report.top3_accuracy >= MIN_TOP3_ACCURACY, report.misses()[:50]


async def test_live_hs_suggestions_meet_the_gate(golden: tuple[GoldenItem, ...]) -> None:
    settings = get_settings()
    if settings.llm_provider_mode != "live" or not build_llm_providers(settings):
        pytest.skip("live eval needs LLM_PROVIDER_MODE=live and at least one provider key")
    report, _ = await run_items(golden, live_router())
    print(report.summary())  # noqa: T201 - the eval's output is its report
    record_metrics(SUITE, report.as_metrics())
    assert report.top3_accuracy >= MIN_TOP3_ACCURACY, report.misses()[:50]
