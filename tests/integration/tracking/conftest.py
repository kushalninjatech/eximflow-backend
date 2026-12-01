"""Fixtures for tracking/freight API tests: the scripted fake provider, a template wording writer
(no model calls), and a fake-model router for tests that exercise AI wording or quote reading."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import FastAPI

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.api.deps import get_recovery_writer, get_tracking_provider_registry
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.tracking.factory import TrackingProviders
from app.clients.tracking.fake import FakeTrackingProvider
from app.services.recovery_wording import TemplateRecoveryWriter
from tests.ai.conftest import config, task


@pytest.fixture
def fake_provider() -> FakeTrackingProvider:
    return FakeTrackingProvider()


@pytest.fixture
def providers(fake_provider: FakeTrackingProvider) -> TrackingProviders:
    return TrackingProviders({"fake": fake_provider}, "fake")


@pytest.fixture
def app(app: FastAPI, providers: TrackingProviders) -> FastAPI:
    app.dependency_overrides[get_tracking_provider_registry] = lambda: providers
    app.dependency_overrides[get_recovery_writer] = TemplateRecoveryWriter
    return app


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


@pytest.fixture
def router(fake_llm: FakeLLMProvider) -> ModelRouter:
    cfg = config(
        freight_quote_extraction=task(output_schema="freight_quote_extraction.v1"),
        recovery_wording=task(output_schema="recovery_wording.v1"),
    )
    return ModelRouter(
        cfg,
        {"anthropic": fake_llm},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
    )
