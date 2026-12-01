"""Deterministic hash-based embeddings for tests: same text, same unit vector, no network.

Vectors are a normalised bag of hashed word features, so texts sharing words are closer than
texts that share none — enough for retrieval tests to be meaningful.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence

from app.clients.embeddings.base import EmbeddingDocument
from app.clients.embeddings.sparse import tokenize


class FakeEmbeddings:
    def __init__(self, dimensions: int = 32, model: str = "fake-embedding") -> None:
        self._dimensions = dimensions
        self._model = model
        self.calls = 0

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def vector(self, text: str) -> list[float]:
        vec = [0.0] * self._dimensions
        for token in tokenize(text) or [text]:
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self._dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[index] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_documents(self, docs: Sequence[EmbeddingDocument]) -> list[list[float]]:
        self.calls += 1
        return [self.vector(d.text) for d in docs]

    async def embed_query(self, text: str) -> list[float]:
        self.calls += 1
        return self.vector(text)

    async def close(self) -> None:
        return None
