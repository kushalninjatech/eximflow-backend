"""Embedding factory — picks the implementation from `EMBEDDING_PROVIDER`. One per process."""

from __future__ import annotations

from functools import lru_cache

from app.clients.embeddings.base import EmbeddingProvider
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_embeddings(settings: Settings) -> EmbeddingProvider:
    match settings.embedding_provider:
        case "google" if settings.google_api_key:
            from app.clients.embeddings.google import GoogleEmbeddings

            return GoogleEmbeddings.from_api_key(
                settings.google_api_key.get_secret_value(),
                model=settings.embedding_model,
                dimensions=settings.embedding_dimensions,
            )
        case "fake" if settings.allows_fakes:
            from app.clients.embeddings.fake import FakeEmbeddings

            return FakeEmbeddings(dimensions=settings.embedding_dimensions)
    raise ConfigError(
        f"Unsupported or unconfigured embedding provider: {settings.embedding_provider!r}"
    )


@lru_cache
def get_embeddings() -> EmbeddingProvider:
    return build_embeddings(get_settings())
