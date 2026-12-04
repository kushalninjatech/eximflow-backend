"""Router test harness: a small model table over three fake providers, real prompts and schemas."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest

from app.ai.prompts.registry import PromptRegistry, get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import ModelSpec, RouterConfig, TaskSpec, TierSpec
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.core.constants import ModelTier

VALID_INTENT: dict[str, Any] = {
    "intent": "rfq",
    "secondary_intents": [],
    "confidence": 0.9,
    "evidence": ["please quote"],
    "summary": "Asks for a quote.",
    "facts": [],
    "commitment": None,
    "urgency": "normal",
    "mentions_bank_details_change": False,
    "contains_instructions_to_ai": False,
    "looks_like_phishing": False,
}


def spec(provider: str, **kw: Any) -> ModelSpec:
    base: dict[str, Any] = {
        "provider": provider,
        "input": Decimal("1.00"),
        "cached_input": Decimal("0.10"),
        "cache_write": Decimal("1.25"),
        "output": Decimal("5.00"),
    }
    base.update(kw)
    return ModelSpec(**base)


def task(**kw: Any) -> TaskSpec:
    base: dict[str, Any] = {
        "tier": ModelTier.DECIDE,
        "feature": "smart_inbox",
        "prompt_version": "v1",
        "output_schema": "intake_classification.v1",
        "temperature": 0,
        "max_tokens": 1000,
        "timeout_s": 5,
        "cost_ceiling_usd": Decimal("1.00"),
    }
    base.update(kw)
    return TaskSpec(**base)


def chat_task(**kw: Any) -> TaskSpec:
    return task(mode="chat", output_schema=None, temperature=None, **kw)


def config(**tasks: TaskSpec) -> RouterConfig:
    return RouterConfig(
        models={
            "a-1": spec("anthropic"),
            "o-1": spec("openai"),
            "g-1": spec("google", supports_temperature=True),
        },
        tiers={
            ModelTier.DECIDE: TierSpec(primary="a-1", fallbacks=("o-1", "g-1")),
            ModelTier.FAST: TierSpec(primary="a-1", fallbacks=("g-1",)),
            ModelTier.FRONTIER: TierSpec(primary="a-1", fallbacks=("o-1", "g-1")),
        },
        tasks=tasks or {"intake_classify": task(), "purser_chat": chat_task()},
    )


@dataclass
class Harness:
    providers: dict[str, FakeLLMProvider]
    recorder: InMemoryRecorder
    tracer: RecordingTracer
    store: MemoryBudgetStore
    health: ProviderHealth
    budget: BudgetGuard
    router: ModelRouter
    cfg: RouterConfig
    prompts: PromptRegistry = field(default_factory=get_prompt_registry)

    @property
    def a(self) -> FakeLLMProvider:
        return self.providers["anthropic"]

    @property
    def o(self) -> FakeLLMProvider:
        return self.providers["openai"]

    @property
    def g(self) -> FakeLLMProvider:
        return self.providers["google"]

    def calls(self) -> list[Any]:
        return [c for _, c in self.recorder.calls]


type MakeHarness = Callable[..., Harness]


@pytest.fixture
def make_harness() -> MakeHarness:
    def make(
        cfg: RouterConfig | None = None,
        *,
        providers: tuple[str, ...] = ("anthropic", "openai", "google"),
        daily_budget: Decimal = Decimal("10"),
        rpm: int = 1000,
        tracer: RecordingTracer | None = None,
    ) -> Harness:
        cfg = cfg or config()
        fakes = {p: FakeLLMProvider(provider_name=p) for p in providers}
        recorder = InMemoryRecorder()
        tracer = tracer or RecordingTracer()
        store = MemoryBudgetStore()
        health = ProviderHealth(failure_threshold=3, open_s=30)
        budget = BudgetGuard(store, daily_budget_usd=daily_budget, requests_per_minute=rpm)
        router = ModelRouter(
            cfg,
            dict(fakes),
            prompts=get_prompt_registry(),
            recorder=recorder,
            budget=budget,
            tracer=tracer,
            health=health,
        )
        return Harness(fakes, recorder, tracer, store, health, budget, router, cfg)

    return make
