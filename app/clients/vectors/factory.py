"""Vector store factory — picks the implementation from `VECTOR_PROVIDER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.vectors.base import VectorStore
from app.core.config import get_settings
from app.core.exceptions import ConfigError


@lru_cache
def get_vector_store() -> VectorStore:
    settings = get_settings()
    match settings.vector_provider:
        case "qdrant":
            from app.clients.vectors.qdrant import QdrantStore

            return QdrantStore(settings)
        case "fake" if settings.allows_fakes:
            from app.clients.vectors.fake import FakeVectorStore

            return FakeVectorStore()
    raise ConfigError(f"Unsupported vector provider: {settings.vector_provider!r}")


async def close_vector_store() -> None:
    if get_vector_store.cache_info().currsize:
        await get_vector_store().close()
        get_vector_store.cache_clear()
