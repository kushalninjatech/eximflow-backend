"""Shared fixtures for the router extensions (ADR 0013 amendment, AG1.5): a model table with
batch prices, regions and families, a speech model, and a prompt registry that also holds the
test-only batch, judge and transcribe tasks."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.ai.prompts.registry import PROMPTS_DIR, PromptRegistry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import RouterConfig, SpeechModelSpec, TaskSpec, TierSpec
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import AIRunRecorder, FeatureGate, InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.speech.fake import FakeSpeechToText
from app.core.constants import ModelTier
from tests.ai.conftest import spec, task

# Test-only tasks reuse the intake-classification schema and get their own prompt files.
EXTRA_PROMPTS = {
    "judge_intent": ("intake_classification.v1", "Judge another model's intent classification."),
    "judge_batch": ("intake_classification.v1", "Judge intent classifications in bulk."),
    "intent_batch": ("intake_classification.v1", "Classify inbound messages in bulk."),
    "note_transcribe": ("transcript.v1", "Transcribe a voice note. Trade vocabulary: CIF, FOB."),
}


def prompt_registry(tmp_path: Path) -> PromptRegistry:
    """The real prompts plus the test-only tasks' prompts."""
    root = tmp_path / "prompts"
    for path in PROMPTS_DIR.glob("*/*.md"):
        target = root / path.parent.name / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text("utf-8"), "utf-8")
    for name, (schema, body) in EXTRA_PROMPTS.items():
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "v1.md").write_text(
            f"---\ntask: {name}\nversion: v1\noutput_schema: {schema}\n"
            f"description: test task\n---\n{body}\n",
            "utf-8",
        )
    return PromptRegistry(root)


def batch_task(**kw: Any) -> TaskSpec:
    return task(mode="batch", temperature=None, **kw)


def transcribe_task(**kw: Any) -> TaskSpec:
    base: dict[str, Any] = {
        "tier": None,
        "mode": "transcribe",
        "output_schema": "transcript.v1",
        "temperature": None,
        "max_tokens": None,
        "primary": "stt-1",
        "fallbacks": ("stt-2",),
        "timeout_s": 30,
        "cost_ceiling_usd": Decimal("0.50"),
    }
    base.update(kw)
    return task(**base)


def ext_config(**overrides: TaskSpec) -> RouterConfig:
    tasks: dict[str, TaskSpec] = {
        "intake_classify": task(),
        "judge_intent": task(feature=None, feature_from_caller=True, exclude_family=True),
        "intent_batch": batch_task(),
        "judge_batch": batch_task(feature=None, feature_from_caller=True, exclude_family=True),
        "note_transcribe": transcribe_task(),
    }
    tasks.update(overrides)
    return RouterConfig(
        models={
            "a-1": spec("anthropic", batch_price_factor=Decimal("0.5")),
            "o-1": spec("openai", batch_price_factor=Decimal("0.5"), allowed_regions=("eu",)),
            "g-1": spec("google", supports_temperature=True, allowed_regions=("in", "global")),
        },
        speech_models={
            "stt-1": SpeechModelSpec(
                provider="speechco", per_minute=Decimal("0.006"), allowed_regions=("in",)
            ),
            "stt-2": SpeechModelSpec(
                provider="otherspeech", per_minute=Decimal("0.012"), allowed_regions=("global",)
            ),
        },
        tiers={
            ModelTier.DECIDE: TierSpec(primary="a-1", fallbacks=("o-1", "g-1")),
            ModelTier.FAST: TierSpec(primary="a-1", fallbacks=("g-1",)),
            ModelTier.FRONTIER: TierSpec(primary="a-1", fallbacks=("o-1", "g-1")),
        },
        tasks=tasks,
    )


@dataclass
class ExtHarness:
    router: ModelRouter
    providers: dict[str, FakeLLMProvider]
    speech: dict[str, FakeSpeechToText]
    recorder: InMemoryRecorder
    store: MemoryBudgetStore
    budget: BudgetGuard
    health: ProviderHealth
    tracer: RecordingTracer
    cfg: RouterConfig

    @property
    def a(self) -> FakeLLMProvider:
        return self.providers["anthropic"]

    @property
    def o(self) -> FakeLLMProvider:
        return self.providers["openai"]

    @property
    def g(self) -> FakeLLMProvider:
        return self.providers["google"]

    def provider_calls(self) -> int:
        llm = sum(len(p.calls) for p in self.providers.values())
        return llm + sum(len(s.calls) for s in self.speech.values())

    def calls(self) -> list[Any]:
        return [c for _, c in self.recorder.calls]


type MakeExt = Callable[..., ExtHarness]


def make_ext(
    tmp_path: Path,
    cfg: RouterConfig | None = None,
    *,
    regions: tuple[str, ...] = (),
    features: FeatureGate | None = None,
    providers: tuple[str, ...] = ("anthropic", "openai", "google"),
    speech: tuple[str, ...] = ("speechco", "otherspeech"),
    daily_budget: Decimal = Decimal("10"),
    rpm: int = 1000,
    recorder: AIRunRecorder | None = None,
) -> ExtHarness:
    """`recorder` replaces the in-memory one (integration tests persist into Postgres)."""
    cfg = cfg or ext_config()
    fakes = {p: FakeLLMProvider(provider_name=p) for p in providers}
    stt = {p: FakeSpeechToText(provider_name=p) for p in speech}
    memory = InMemoryRecorder()
    store = MemoryBudgetStore()
    budget = BudgetGuard(store, daily_budget_usd=daily_budget, requests_per_minute=rpm)
    health = ProviderHealth(failure_threshold=3, open_s=30)
    tracer = RecordingTracer()
    router = ModelRouter(
        cfg,
        dict(fakes),
        prompts=prompt_registry(tmp_path),
        recorder=recorder or memory,
        budget=budget,
        tracer=tracer,
        health=health,
        features=features,
        speech=dict(stt),
        allowed_regions=regions,
    )
    return ExtHarness(router, fakes, stt, memory, store, budget, health, tracer, cfg)
