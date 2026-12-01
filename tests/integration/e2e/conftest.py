"""Fixtures for the cross-module end-to-end tests: the API on the test database with RustFS
storage, Qdrant vectors (memory index), a fake task queue and the scripted fake tracking
provider."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_memory_index,
    get_object_storage,
    get_queue,
    get_tracking_provider_registry,
)
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.s3 import S3Storage
from app.clients.tracking.factory import TrackingProviders
from app.clients.tracking.fake import FakeTrackingProvider
from app.clients.vectors.qdrant import QdrantStore
from app.core.config import Settings
from app.db.vectors import VectorRepository, ensure_vector_collections
from app.services.memory_index import MemoryIndex
from tests.integration.e2e.support import DIMS


@pytest.fixture(scope="module")
async def s3(stack_settings: Settings) -> S3Storage:
    storage = S3Storage(stack_settings)
    await storage.ensure_bucket()
    return storage


@pytest.fixture(scope="module")
async def qdrant(stack_settings: Settings) -> AsyncIterator[QdrantStore]:
    store = QdrantStore(stack_settings)
    await ensure_vector_collections(store, dense_size=DIMS)
    yield store
    await store.close()


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def tracking() -> TrackingProviders:
    return TrackingProviders({"fake": FakeTrackingProvider()}, "fake")


@pytest.fixture
def memory_index(qdrant: QdrantStore) -> MemoryIndex:
    return MemoryIndex(VectorRepository(qdrant), FakeEmbeddings(dimensions=DIMS))


@pytest.fixture
def app(
    app: FastAPI,
    s3: S3Storage,
    queue: FakeTaskQueue,
    tracking: TrackingProviders,
    memory_index: MemoryIndex,
) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: s3
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_tracking_provider_registry] = lambda: tracking
    app.dependency_overrides[get_memory_index] = lambda: memory_index
    return app
