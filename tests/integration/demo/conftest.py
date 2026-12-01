"""The demo workspaces, seeded once per test session on the container database (ADR 0064)."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.seed.demo import DemoReport, DemoWorld, seed_demo


@pytest.fixture(scope="session")
async def demo_world(api_sessions: async_sessionmaker[AsyncSession]) -> DemoWorld:
    return DemoWorld(api_sessions)


@pytest.fixture(scope="session")
async def demo(demo_world: DemoWorld) -> list[DemoReport]:
    return await seed_demo(demo_world.sessions, world=demo_world)
