"""Fixtures for the deterministic (L0) desk scenario suite on the real database: the scenario
desk registered (the event hook opens its cases), its selector task on a scripted fake provider
through the real router, the real runtime and single-flight runner, and a person who approves
through the HTTP API."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import AbstractAsyncContextManager

import httpx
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
from evals.suites.desks.runner import ScenarioRunner
from evals.suites.desks.scenario import TimelineDesk, TimelineFeed, oracle_selector, scenario_router
from tests.integration.conftest import Workspace


@pytest.fixture
def feed() -> TimelineFeed:
    return TimelineFeed()


@pytest.fixture
def scenario_desk(feed: TimelineFeed) -> Iterator[TimelineDesk]:
    """The scenario desk is this deployment's only desk while the test runs."""
    desk = TimelineDesk(feed)
    with desks.override(desk):
        install(desks)
        yield desk
    install(desks)


@pytest.fixture
def selector_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic", default=oracle_selector())


@pytest.fixture
def router(
    selector_llm: FakeLLMProvider, api_sessions: async_sessionmaker[AsyncSession]
) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, api_sessions)

    recorder = AIRunService(scope)
    return scenario_router({selector_llm.name: selector_llm}, recorder, features=recorder)


@pytest.fixture
def turn_runner(
    api_sessions: async_sessionmaker[AsyncSession],
    router: ModelRouter,
    scenario_desk: TimelineDesk,
) -> DeskTurnRunner:
    runtime = DeskRuntime(
        api_sessions,
        registry=desks,
        selector=ModelDeskSelector(router),
        queue=FakeTaskQueue(),
        settings=DeskRuntimeSettings(),
    )
    return DeskTurnRunner(runtime, MemoryLockStore())


class HttpPerson:
    """The workspace owner approving on the Approvals screen (POST /approvals/{id}/approve)."""

    def __init__(self, client: httpx.AsyncClient, ws: Workspace) -> None:
        self._client = client
        self._ws = ws
        self.approved: list[uuid.UUID] = []

    async def approve(self, approval_id: uuid.UUID) -> None:
        r = await self._client.post(
            f"/api/v1/approvals/{approval_id}/approve", json={}, headers=self._ws.headers()
        )
        assert r.status_code == 200, r.text
        self.approved.append(approval_id)


@pytest.fixture
def person(client: httpx.AsyncClient, ws: Workspace) -> HttpPerson:
    return HttpPerson(client, ws)


@pytest.fixture
def scenarios(
    ws: Workspace, turn_runner: DeskTurnRunner, feed: TimelineFeed, person: HttpPerson
) -> ScenarioRunner:
    return ScenarioRunner(ws.sessions, ws.tenant_id, turns=turn_runner, feed=feed, person=person)
