"""`VectorRepository` — the only way to Qdrant (ADR 0005, CLAUDE.md hard rule 1).

Every method takes a `TenantContext`; the tenant id is passed to the store, which adds it to the
payload on write and to the filter on read/delete/count. Callers can filter on a collection's
declared payload keys only and can never name `tenant_id` themselves. Postgres stays the source of
truth: points carry ids of rows and enough payload to filter; indexing is driven by the outbox.
"""

from __future__ import annotations

import uuid
import weakref
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.clients.vectors.base import (
    TENANT_KEY,
    MatchAny,
    PayloadValue,
    SparseVector,
    VectorHit,
    VectorPoint,
    VectorStore,
)
from app.core.tenancy import TenantContext

MAX_LIMIT = 100


class VectorCollection(StrEnum):
    MEMORIES = "memories"
    DOCUMENT_CHUNKS = "document_chunks"
    MESSAGE_CHUNKS = "message_chunks"
    PRODUCTS = "products"


@dataclass(frozen=True, slots=True)
class CollectionSpec:
    # Payload keys callers may filter on (each gets a keyword index).
    filter_keys: tuple[str, ...]


COLLECTIONS: dict[VectorCollection, CollectionSpec] = {
    VectorCollection.MEMORIES: CollectionSpec(("scope", "scope_id", "kind", "status")),
    VectorCollection.DOCUMENT_CHUNKS: CollectionSpec(
        ("document_id", "document_type", "shipment_id")
    ),
    VectorCollection.MESSAGE_CHUNKS: CollectionSpec(("thread_id", "channel", "party_id")),
    VectorCollection.PRODUCTS: CollectionSpec(("product_id", "hs_code", "status")),
}


type FilterValue = str | int | bool | Sequence[str] | Sequence[int]


@dataclass(frozen=True, slots=True)
class VectorRecord:
    id: uuid.UUID
    dense: Sequence[float]
    payload: Mapping[str, PayloadValue]
    sparse: SparseVector | None = None


async def ensure_vector_collections(store: VectorStore, *, dense_size: int) -> None:
    """Create collections and payload indexes (idempotent). Schema only: reads no tenant data."""
    for collection, spec in COLLECTIONS.items():
        await store.ensure_collection(
            collection.value, dense_size=dense_size, keyword_indexes=spec.filter_keys
        )


# Collections already ensured, per store (weakly held: test stores come and go).
_ENSURED: weakref.WeakKeyDictionary[VectorStore, set[str]] = weakref.WeakKeyDictionary()


class VectorRepository:
    def __init__(self, store: VectorStore) -> None:
        self._store = store

    async def _ensure(self, collection: VectorCollection, dense_size: int) -> None:
        """Create the collection on first write in this process (idempotent). A fresh cell must
        not fail its first vector write because startup provisioning hasn't run yet."""
        try:
            done = _ENSURED.setdefault(self._store, set())
        except TypeError:  # an unhashable store: ensure every time (still idempotent)
            done = set()
        if collection.value in done:
            return
        await self._store.ensure_collection(
            collection.value,
            dense_size=dense_size,
            keyword_indexes=COLLECTIONS[collection].filter_keys,
        )
        done.add(collection.value)

    async def upsert(
        self, ctx: TenantContext, collection: VectorCollection, records: Sequence[VectorRecord]
    ) -> None:
        if records:
            await self._ensure(collection, len(records[0].dense))
        points = []
        for r in records:
            if TENANT_KEY in r.payload and r.payload[TENANT_KEY] != str(ctx.tenant_id):
                raise ValueError("payload tenant_id does not match the tenant context")
            points.append(VectorPoint(id=r.id, dense=r.dense, payload=r.payload, sparse=r.sparse))
        await self._store.upsert(collection.value, ctx.tenant_id, points)

    async def search(
        self,
        ctx: TenantContext,
        collection: VectorCollection,
        *,
        dense: Sequence[float],
        sparse: SparseVector | None = None,
        filters: Mapping[str, FilterValue] | None = None,
        limit: int = 10,
    ) -> list[VectorHit]:
        """Dense search, or hybrid (dense + sparse, RRF) when `sparse` is given."""
        if not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
        return await self._store.query(
            collection.value,
            ctx.tenant_id,
            dense=dense,
            sparse=sparse,
            conditions=_conditions(collection, filters),
            limit=limit,
        )

    async def delete(
        self, ctx: TenantContext, collection: VectorCollection, ids: Sequence[uuid.UUID]
    ) -> None:
        await self._store.delete(collection.value, ctx.tenant_id, ids)

    async def delete_tenant(self, ctx: TenantContext) -> None:
        """Remove every point of the context's tenant from every collection (ADR 0068)."""
        for collection in COLLECTIONS:
            await self._store.delete_tenant(collection.value, ctx.tenant_id)

    async def count(
        self,
        ctx: TenantContext,
        collection: VectorCollection,
        filters: Mapping[str, FilterValue] | None = None,
    ) -> int:
        return await self._store.count(
            collection.value, ctx.tenant_id, _conditions(collection, filters)
        )


def _conditions(
    collection: VectorCollection, filters: Mapping[str, FilterValue] | None
) -> list[MatchAny]:
    allowed = COLLECTIONS[collection].filter_keys
    conditions: list[MatchAny] = []
    for key, value in (filters or {}).items():
        if key == TENANT_KEY:
            raise ValueError("tenant_id comes from the tenant context, never from a filter")
        if key not in allowed:
            raise ValueError(f"{key!r} is not a filter key of {collection.value}")
        values: tuple[str | int | bool, ...] = (
            (value,) if isinstance(value, str | int | bool) else tuple(value)
        )
        if not values:
            raise ValueError(f"filter {key!r} has no values")
        conditions.append(MatchAny(key, values))
    return conditions
