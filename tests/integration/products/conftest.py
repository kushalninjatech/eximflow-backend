"""Products and pricing on the real test database: fake storage, queue and scanner for image
uploads (record framework files)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from tests.integration.products.support import ensure_tariff_lines


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


@pytest.fixture(autouse=True)
async def tariff_lines(owner_sessions: async_sessionmaker[AsyncSession]) -> None:
    await ensure_tariff_lines(owner_sessions)
