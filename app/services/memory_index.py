"""The vector side of memory retrieval (ADR 0005, 0014, 0060).

Only confirmed memories are indexed, in the tenant-partitioned `memories` collection, through
`VectorRepository` (the tenant filter is always applied there). Postgres stays the source of truth:
every hit is re-checked against `memory_items` (status, validity, scope) before use, and a missing
or stale point is rebuilt by the nightly consolidation.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.clients.embeddings.base import EmbeddingDocument, EmbeddingProvider
from app.clients.embeddings.sparse import encode_sparse
from app.core.purser_constants import MemoryStatus
from app.core.tenancy import TenantContext
from app.db.vectors import FilterValue, VectorCollection, VectorRecord, VectorRepository

TENANT_SCOPE_ID = "tenant"


@dataclass(frozen=True)
class IndexEntry:
    id: uuid.UUID
    text: str
    scope: str
    scope_ref: str  # party/product/user id, lane key, or "tenant"
    kind: str


class MemoryIndex:
    def __init__(self, vectors: VectorRepository, embeddings: EmbeddingProvider) -> None:
        self._vectors = vectors
        self._embeddings = embeddings

    async def upsert(self, ctx: TenantContext, entries: Sequence[IndexEntry]) -> None:
        if not entries:
            return
        dense = await self._embeddings.embed_documents(
            [EmbeddingDocument(text=e.text, title=e.scope) for e in entries]
        )
        await self._vectors.upsert(
            ctx,
            VectorCollection.MEMORIES,
            [
                VectorRecord(
                    id=e.id,
                    dense=vec,
                    sparse=encode_sparse(e.text),
                    payload={
                        "scope": e.scope,
                        "scope_id": e.scope_ref,
                        "kind": e.kind,
                        "status": MemoryStatus.CONFIRMED.value,
                    },
                )
                for e, vec in zip(entries, dense, strict=True)
            ],
        )

    async def delete(self, ctx: TenantContext, ids: Sequence[uuid.UUID]) -> None:
        if ids:
            await self._vectors.delete(ctx, VectorCollection.MEMORIES, ids)

    async def search(
        self, ctx: TenantContext, query: str, *, scope_refs: Sequence[str] | None, limit: int
    ) -> list[uuid.UUID]:
        """Hybrid (dense + sparse) search over confirmed memories (in these scopes, or any)."""
        if scope_refs is not None and not scope_refs:
            return []
        dense = await self._embeddings.embed_query(query)
        filters: dict[str, FilterValue] = {"status": MemoryStatus.CONFIRMED.value}
        if scope_refs is not None:
            filters["scope_id"] = list(scope_refs)
        hits = await self._vectors.search(
            ctx,
            VectorCollection.MEMORIES,
            dense=dense,
            sparse=encode_sparse(query),
            filters=filters,
            limit=limit,
        )
        return [h.id for h in hits]
