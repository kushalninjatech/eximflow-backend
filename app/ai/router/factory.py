"""Assemble a `ModelRouter` from settings and the client factories (one per process)."""

from __future__ import annotations

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import AIRunRecorder, FeatureGate
from app.ai.router.router import ModelRouter
from app.clients.budget.factory import get_budget_store
from app.clients.llm.factory import get_llm_providers
from app.clients.llmtrace.factory import get_llm_tracer
from app.clients.speech.factory import get_speech_providers
from app.core.config import get_settings

_health: ProviderHealth | None = None


def build_model_router(recorder: AIRunRecorder) -> ModelRouter:
    """Workers pass an `AIRunService` bound to their session factory as the recorder; it is also
    the router's AI-switch backstop (ADR 0080)."""
    global _health
    settings = get_settings()
    if _health is None:
        _health = ProviderHealth(
            failure_threshold=settings.ai_circuit_failure_threshold,
            open_s=settings.ai_circuit_open_s,
        )
    return ModelRouter(
        get_router_config(),
        get_llm_providers(),
        prompts=get_prompt_registry(),
        recorder=recorder,
        budget=BudgetGuard(
            get_budget_store(),
            daily_budget_usd=settings.ai_daily_budget_usd,
            requests_per_minute=settings.ai_requests_per_minute,
        ),
        tracer=get_llm_tracer(),
        health=_health,
        features=recorder if isinstance(recorder, FeatureGate) else None,
        speech=get_speech_providers(),
        allowed_regions=settings.ai_allowed_regions,
    )
