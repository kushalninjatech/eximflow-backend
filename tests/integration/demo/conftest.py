"""The demo workspaces, seeded once per test session on the container database (ADR 0064)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.seed.demo import DemoReport, DemoWorld, seed_demo
from tests.integration.screening.conftest import _clear_lists


@pytest.fixture(scope="session")
async def demo_world(api_sessions: async_sessionmaker[AsyncSession]) -> DemoWorld:
    return DemoWorld(api_sessions)


@pytest.fixture(scope="session")
async def demo(demo_world: DemoWorld) -> list[DemoReport]:
    return await seed_demo(demo_world.sessions, world=demo_world)


@pytest.fixture(autouse=True, scope="module")
async def _no_screening_list_after(
    api_sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[None]:
    """The `work_ai` module loads the synthetic screening list (#272), and the list tables are
    global: every module here ends with no current list, as the screening tests do, so the
    worker's later modules never screen their parties against it (two screened parties can't
    be merged, for one)."""
    yield
    await _clear_lists(api_sessions)
