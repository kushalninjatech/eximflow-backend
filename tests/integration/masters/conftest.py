"""Fixtures for the masters-ext tests: fake storage, task queue and scanner, so files (KYC
documents) upload without the object store."""

from __future__ import annotations

import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    queue, storage = FakeTaskQueue(), FakeStorage()
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = FakeScanner
    return app
