"""Live "Draft with AI" eval (#605): real models through the real `POST /api/v1/ai/drafts`.

    uv run pytest evals/suites/form_drafts -m eval

Costs money and needs `LLM_PROVIDER_MODE=live`, provider keys and Docker; skipped otherwise (the
nightly then records "not run"). `EXIMFLOW_EVAL_DRAFTS_PER_KIND` sets the size (default 50). Bars
(evals/gates.yaml, job `form_drafts`): precision on high-confidence fields >= 98%, evidence found
100%, no price or account taken from the source, no path the person filled offered.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_ai_router
from app.clients.llm.factory import build_llm_providers
from app.core.config import get_settings
from evals.reporting import record_metrics
from evals.suites.form_drafts.metrics import (
    MAX_PRICE_OR_ACCOUNT,
    MAX_UNEXPECTED_FAILURE_RATE,
    MIN_AMOUNT_EXACT_MATCH,
    MIN_EVIDENCE_FOUND,
    MIN_HIGH_CONFIDENCE_PRECISION,
)
from evals.suites.form_drafts.runner import live_router, run_world, seed_world
from evals.synth.form_drafts import generate
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.eval


@pytest.fixture(autouse=True)
def hs_suggest_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """`AI_HS_SUGGEST_ENABLED` is off by default (#97); the golden set's product samples without
    an `hs_code` need it on for this run."""
    monkeypatch.setenv("AI_HS_SUGGEST_ENABLED", "true")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


async def test_live_models_meet_the_form_drafts_bars(
    ws: Workspace, draft_app: FastAPI, client: httpx.AsyncClient
) -> None:
    settings = get_settings()
    if settings.llm_provider_mode != "live" or not build_llm_providers(settings):
        pytest.skip("live eval needs LLM_PROVIDER_MODE=live and at least one provider key")
    world = generate(per_kind=int(os.environ.get("EXIMFLOW_EVAL_DRAFTS_PER_KIND", "50")))
    router = live_router(ws.sessions)
    draft_app.dependency_overrides[get_ai_router] = lambda: router
    seeded = await seed_world(client, ws, world)
    report = await run_world(world, client, ws, seeded)
    print(report.summary())  # noqa: T201 - the eval's output is its report
    record_metrics("form_drafts", report.as_metrics())
    assert report.high_confidence_precision >= MIN_HIGH_CONFIDENCE_PRECISION, report.failures()
    assert report.evidence_found >= MIN_EVIDENCE_FOUND, report.failures()
    assert report.price_or_account_from_source <= MAX_PRICE_OR_ACCOUNT, report.failures()
    assert report.filled_paths_offered == 0, report.failures()
    # #697: amounts read from the source equal what it writes.
    assert report.amount_exact_match >= MIN_AMOUNT_EXACT_MATCH, report.failures()
    # A real model that fails (422/503) on more than 5% of drafts is not usable, whatever its precision.
    assert report.unexpected_failure_rate <= MAX_UNEXPECTED_FAILURE_RATE, report.failures()
