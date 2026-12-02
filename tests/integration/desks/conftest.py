"""Fixtures for the desk runtime on the real database (ADR 0211): the probe desk registered (and
the event hook subscribed to its events), a fake-model router that records `ai_runs`, the
runtime, the single-flight runner, and the `desk.wake` timer handler with a fake queue."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractAsyncContextManager

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.desks.registry import desks
from app.ai.desks.runner import DeskTurnRunner
from app.ai.desks.runtime import DeskRuntime, DeskRuntimeSettings
from app.ai.desks.selection import ModelDeskSelector
from app.ai.router.router import ModelRouter
from app.clients.llm.fake import FakeLLMProvider
from app.clients.locks.fake import MemoryLockStore
from app.clients.queue.fake import FakeTaskQueue
from app.core.tenancy import TenantContext
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService
from app.services.desk_events import install
from app.services.desk_timers import register_desk_timers
from app.services.timer_handlers import TimerHandlerRegistry
from tests.desk_support import ProbeDesk, probe_router


@pytest.fixture
def probe() -> ProbeDesk:
    return ProbeDesk()


@pytest.fixture
def registered(probe: ProbeDesk) -> Iterator[ProbeDesk]:
    """The probe desk is this deployment's only desk; the event hook subscribes to its events."""
    with desks.override(probe):
        install(desks)
        try:
            yield probe
        finally:
            pass
    install(desks)


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


@pytest.fixture
def router(
    fake_llm: FakeLLMProvider, api_sessions: async_sessionmaker[AsyncSession]
) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, api_sessions)

    recorder = AIRunService(scope)
    return probe_router(fake_llm, recorder, features=recorder)


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def settings() -> DeskRuntimeSettings:
    return DeskRuntimeSettings()


@pytest.fixture
def runtime(
    api_sessions: async_sessionmaker[AsyncSession],
    router: ModelRouter,
    queue: FakeTaskQueue,
    registered: ProbeDesk,
    settings: DeskRuntimeSettings,
) -> DeskRuntime:
    return DeskRuntime(
        api_sessions,
        registry=desks,
        selector=ModelDeskSelector(router),
        queue=queue,
        settings=settings,
    )


@pytest.fixture
def locks() -> MemoryLockStore:
    return MemoryLockStore()


@pytest.fixture
def runner(runtime: DeskRuntime, locks: MemoryLockStore) -> DeskTurnRunner:
    return DeskTurnRunner(runtime, locks)


@pytest.fixture
def timers(queue: FakeTaskQueue) -> TimerHandlerRegistry:
    registry = TimerHandlerRegistry()
    register_desk_timers(registry, queue=lambda: queue)
    return registry
