"""AI off: with `AI_ENABLED=false`, every job in `app/ai/router/tasks.yaml` is refused before any
provider call (plan §9 AG1.6 "AI off", hard rule 12).

The router is the production one: the real `tasks.yaml` and prompts, a fake adapter under every
provider and speech provider name, and the production feature gate (`AIRunService`, reading the
deployment switches). The workspace's own switches are never read: the gate's database scope
fails the test if it is touched. Batch and transcribe tasks are added to the real file's copy so
every mode the router has is covered, whatever `tasks.yaml` holds today.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from decimal import Decimal

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import RouterConfig, SpeechModelSpec, TaskSpec, get_router_config
from app.ai.router.recording import FeatureGate
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.speech.fake import FakeSpeechToText
from app.core.ai_features import FeatureReason
from app.core.config import get_settings
from app.core.constants import ModelTier
from app.core.tenancy import TenantContext
from app.repositories.ai_run import AIRunRepositories
from app.services.ai_run_service import AIRunService
from evals.suites.ai_off import CountingRecorder, check_modes_handled, drive_every_task
from tests.ai.conftest import VALID_INTENT
from tests.ai_switches import StubFeatures

PROBE_BATCH = "ai_off_probe_batch"
PROBE_TRANSCRIBE = "ai_off_probe_transcribe"


@pytest.fixture
def ai_off(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AI_ENABLED", "false")
    get_settings.cache_clear()
    try:
        assert get_settings().ai_enabled is False
        yield
    finally:
        monkeypatch.delenv("AI_ENABLED")
        get_settings.cache_clear()


@asynccontextmanager
async def no_database(ctx: TenantContext) -> AsyncIterator[AIRunRepositories]:
    raise AssertionError("with AI off the feature gate must not read the workspace's switches")
    yield  # pragma: no cover


def every_mode(cfg: RouterConfig) -> RouterConfig:
    """The real tasks plus one batch and one transcribe task (no such job ships in AG1)."""
    batch_model = next(m for m, s in cfg.models.items() if s.batch_price_factor)
    return RouterConfig(
        models=cfg.models,
        speech_models={
            **cfg.speech_models,
            "stt-probe": SpeechModelSpec(provider="speechprobe", per_minute=Decimal("0.01")),
        },
        tiers=cfg.tiers,
        tasks={
            **cfg.tasks,
            PROBE_BATCH: TaskSpec(
                tier=ModelTier.FAST,
                feature="smart_inbox",
                mode="batch",
                prompt_version="v1",
                output_schema="intake_classification.v1",
                primary=batch_model,
                fallbacks=(),
                max_tokens=512,
                timeout_s=30,
                cost_ceiling_usd=Decimal("0.05"),
            ),
            PROBE_TRANSCRIBE: TaskSpec(
                feature="smart_inbox",
                mode="transcribe",
                prompt_version="v1",
                output_schema="transcript.v1",
                primary="stt-probe",
                timeout_s=30,
                cost_ceiling_usd=Decimal("0.50"),
            ),
        },
    )


def build(
    cfg: RouterConfig, features: FeatureGate
) -> tuple[ModelRouter, dict[str, FakeLLMProvider], dict[str, FakeSpeechToText], CountingRecorder]:
    providers = {
        p: FakeLLMProvider(provider_name=p, default=lambda _: dict(VALID_INTENT))
        for p in {s.provider for s in cfg.models.values()}
    }
    speech = {
        p: FakeSpeechToText(provider_name=p)
        for p in {s.provider for s in cfg.speech_models.values()}
    }
    recorder = CountingRecorder()
    router = ModelRouter(
        cfg,
        dict(providers),
        prompts=get_prompt_registry(),
        recorder=recorder,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(100), requests_per_minute=10_000
        ),
        features=features,
        speech=dict(speech),
    )
    return router, providers, speech, recorder


def test_the_suite_knows_every_task_mode() -> None:
    check_modes_handled()


async def test_no_job_in_tasks_yaml_calls_a_provider_with_ai_off(
    ai_off: None, tenant_a: TenantContext
) -> None:
    real = get_router_config()
    cfg = every_mode(real)
    router, providers, speech, recorder = build(cfg, AIRunService(no_database))
    outcomes = await drive_every_task(
        router, tenant_a, providers=providers, speech=speech, recorder=recorder
    )
    assert {o.task for o in outcomes} == set(real.tasks) | {PROBE_BATCH, PROBE_TRANSCRIBE}
    assert {o.mode for o in outcomes} == {"structured", "chat", "planner", "batch", "transcribe"}
    for o in outcomes:
        assert o.refused_cleanly, o
        assert o.error is not None
        assert o.error.details is not None
        assert o.error.details["code"] == "ai_feature_disabled"
        assert o.error.details["reason"] == FeatureReason.AI_OFF_FOR_DEPLOYMENT.value
        assert o.error.feature == (o.feature or "smart_inbox")
    assert all(p.calls == [] for p in providers.values())
    assert all(s.calls == [] for s in speech.values())
    assert recorder.started == recorder.calls == 0


async def test_the_same_harness_does_reach_the_provider_with_ai_on(tenant_a: TenantContext) -> None:
    """Control: the zero above is the switch's doing, not a harness that can't call anything."""
    assert get_settings().ai_enabled is True
    router, providers, speech, recorder = build(every_mode(get_router_config()), StubFeatures())
    [outcome] = await drive_every_task(
        router,
        tenant_a,
        providers=providers,
        speech=speech,
        recorder=recorder,
        tasks=["intake_classify"],
    )
    assert outcome.error is None
    assert outcome.provider_calls == 1
    assert outcome.runs_started == 1
