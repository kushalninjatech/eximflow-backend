"""Embedding port (ADR 0004, 0014). Vendor-free.

Dense embeddings come from a provider; the sparse side of hybrid search is computed locally
(`app.clients.embeddings.sparse`), so it needs no model and no network.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class EmbeddingDocument:
    text: str
    title: str | None = None


class EmbeddingProvider(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed_documents(self, docs: Sequence[EmbeddingDocument]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...

    async def close(self) -> None: ...


class EmbeddingError(Exception):
    """The provider failed to embed. Indexing retries via the outbox; search degrades."""
