"""Reference data loaded once into the test database, and an API client reading it as the app role."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_reference_db
from app.db.session import system_session
from app.repositories.reference import UpsertResult


@pytest.fixture
async def ref_client(
    app: FastAPI,
    first_load: dict[str, UpsertResult],
    app_sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[httpx.AsyncClient]:
    async def _db() -> AsyncIterator[AsyncSession]:
        async with system_session(app_sessions) as session:
            yield session

    app.dependency_overrides[get_reference_db] = _db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
