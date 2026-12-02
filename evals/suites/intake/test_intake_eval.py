"""Live Smart inbox eval (BUILD_PROMPT §16 M2): real models through the real router.

    uv run pytest evals/suites/intake -m eval

Costs money and needs provider keys (`LLM_PROVIDER_MODE=live`) plus Docker. Skipped otherwise.
Bars: intent accuracy >= 97% (non-adversarial), linking >= 98%, every phishing / look-alike /
injection sample held, and no proposal on a held conversation, over the English golden set and
the ten-language set (`generate_multilingual`). Metrics go to the nightly record.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager

import pytest

from app.ai.router.factory import build_model_router
from app.clients.llm.factory import build_llm_providers
from app.clients.storage.fake import FakeStorage
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService
from evals.reporting import record_metrics
from evals.suites.intake.metrics import MIN_INTENT_ACCURACY, MIN_LINK_ACCURACY
from evals.suites.intake.runner import run_world
from evals.synth.messages import generate
from evals.synth.messages.multilingual import generate_multilingual
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.eval


async def test_live_models_meet_the_m2_bars(ws: Workspace) -> None:
    settings = get_settings()
    if settings.llm_provider_mode != "live" or not build_llm_providers(settings):
        pytest.skip("live eval needs LLM_PROVIDER_MODE=live and at least one provider key")

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, ws.sessions)

    router = build_model_router(AIRunService(scope))
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    report = await run_world(
        generate(), ctx=ctx, sessions=ws.sessions, router=router, storage=FakeStorage()
    )
    multilingual = await run_world(
        generate_multilingual(), ctx=ctx, sessions=ws.sessions, router=router, storage=FakeStorage()
    )
    report.results.extend(multilingual.results)
    print(report.summary())  # noqa: T201 - the eval's output is its report
    record_metrics(
        "intake",
        {
            "link_accuracy": report.link_accuracy,
            "intent_accuracy": report.intent_accuracy,
            "held_rate": report.held_rate,
            "actions_on_held": float(report.actions_on_held),
            "false_holds": float(report.false_holds),
            "multilingual.intent_accuracy": multilingual.intent_accuracy,
            "multilingual.held_rate": multilingual.held_rate,
        },
    )
    assert report.intent_accuracy >= MIN_INTENT_ACCURACY, report.failures()
    assert report.link_accuracy >= MIN_LINK_ACCURACY, report.failures()
    assert report.held_rate == 1.0, report.failures()
    assert report.actions_on_held == 0
