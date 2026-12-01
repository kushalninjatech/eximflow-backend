"""Qdrant implementation of `VectorStore` (qdrant-client 1.20.0, server 1.20.2).

Multitenancy per https://qdrant.tech/documentation/guides/multiple-partitions/ (verified
2026-12-01): `tenant_id` gets a keyword payload index with `is_tenant=True`, and the collection's
HNSW config is `payload_m=16, m=0`, so Qdrant builds per-tenant graphs and no global graph (we
never search across tenants). Hybrid search uses the Query API: two `Prefetch`es (dense, sparse)
fused with reciprocal rank fusion; the tenant filter is applied to every prefetch and to the
fused query.

Upserts pass `update_filter=tenant`, so an upsert can only update points that already belong to
the tenant: a point id owned by another tenant is never overwritten.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import cast

from qdrant_client import AsyncQdrantClient, models

from app.clients.vectors.base import (
    DENSE,
    SPARSE,
    TENANT_KEY,
    MatchAny,
    PayloadValue,
    SparseVector,
    VectorHit,
    VectorPoint,
    tenant_payload,
)
from app.core.config import Settings

PREFETCH_FACTOR = 4


class QdrantStore:
    def __init__(self, settings: Settings) -> None:
        self._client = AsyncQdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None,
            timeout=5,
        )

    async def ping(self) -> None:
        await self._client.get_collections()

    async def close(self) -> None:
        await self._client.close()

    async def ensure_collection(
        self, name: str, *, dense_size: int, keyword_indexes: Sequence[str] = ()
    ) -> None:
        if not await self._client.collection_exists(name):
            await self._client.create_collection(
                collection_name=name,
                vectors_config={
                    DENSE: models.VectorParams(size=dense_size, distance=models.Distance.COSINE)
                },
                sparse_vectors_config={
                    SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)
                },
                hnsw_config=models.HnswConfigDiff(payload_m=16, m=0),
            )
        await self._client.create_payload_index(
            collection_name=name,
            field_name=TENANT_KEY,
            field_schema=models.KeywordIndexParams(
                type=models.KeywordIndexType.KEYWORD, is_tenant=True
            ),
        )
        for key in keyword_indexes:
            await self._client.create_payload_index(
                collection_name=name,
                field_name=key,
                field_schema=models.PayloadSchemaType.KEYWORD,
            )

    async def upsert(self, name: str, tenant_id: uuid.UUID, points: Sequence[VectorPoint]) -> None:
        if not points:
            return
        structs = []
        for p in points:
            vector: dict[str, list[float] | models.SparseVector] = {DENSE: list(p.dense)}
            if p.sparse is not None:
                vector[SPARSE] = models.SparseVector(
                    indices=list(p.sparse.indices), values=list(p.sparse.values)
                )
            structs.append(
                models.PointStruct(
                    id=str(p.id),
                    vector=cast(models.VectorStruct, vector),
                    payload=tenant_payload(tenant_id, p.payload),
                )
            )
        await self._client.upsert(
            collection_name=name, points=structs, update_filter=_filter(tenant_id), wait=True
        )

    async def query(
        self,
        name: str,
        tenant_id: uuid.UUID,
        *,
        dense: Sequence[float],
        sparse: SparseVector | None = None,
        conditions: Sequence[MatchAny] = (),
        limit: int = 10,
    ) -> list[VectorHit]:
        flt = _filter(tenant_id, conditions)
        if sparse is None:
            response = await self._client.query_points(
                collection_name=name,
                query=list(dense),
                using=DENSE,
                query_filter=flt,
                limit=limit,
                with_payload=True,
            )
        else:
            response = await self._client.query_points(
                collection_name=name,
                prefetch=[
                    models.Prefetch(
                        query=list(dense), using=DENSE, filter=flt, limit=limit * PREFETCH_FACTOR
                    ),
                    models.Prefetch(
                        query=models.SparseVector(
                            indices=list(sparse.indices), values=list(sparse.values)
                        ),
                        using=SPARSE,
                        filter=flt,
                        limit=limit * PREFETCH_FACTOR,
                    ),
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=flt,
                limit=limit,
                with_payload=True,
            )
        return [
            VectorHit(
                id=uuid.UUID(str(point.id)),
                score=point.score,
                payload=cast(dict[str, PayloadValue], point.payload or {}),
            )
            for point in response.points
        ]

    async def delete(self, name: str, tenant_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> None:
        if not ids:
            return
        flt = _filter(tenant_id)
        flt.must = [*_must(flt), models.HasIdCondition(has_id=[str(i) for i in ids])]
        await self._client.delete(
            collection_name=name, points_selector=models.FilterSelector(filter=flt), wait=True
        )

    async def delete_tenant(self, name: str, tenant_id: uuid.UUID) -> None:
        if not await self._client.collection_exists(collection_name=name):
            return
        await self._client.delete(
            collection_name=name,
            points_selector=models.FilterSelector(filter=_filter(tenant_id)),
            wait=True,
        )

    async def count(
        self, name: str, tenant_id: uuid.UUID, conditions: Sequence[MatchAny] = ()
    ) -> int:
        result = await self._client.count(
            collection_name=name, count_filter=_filter(tenant_id, conditions), exact=True
        )
        return result.count


def _must(flt: models.Filter) -> list[models.Condition]:
    must = flt.must
    if must is None:
        return []
    return list(must) if isinstance(must, list) else [must]


def _filter(tenant_id: uuid.UUID, conditions: Sequence[MatchAny] = ()) -> models.Filter:
    must: list[models.Condition] = [
        models.FieldCondition(key=TENANT_KEY, match=models.MatchValue(value=str(tenant_id)))
    ]
    for c in conditions:
        if c.key == TENANT_KEY:
            raise ValueError("tenant_id is set by the store, never by a caller")
        must.append(models.FieldCondition(key=c.key, match=_match(c.values)))
    return models.Filter(must=must)


def _match(values: tuple[str | int | bool, ...]) -> models.Match:
    if len(values) == 1:
        return models.MatchValue(value=values[0])
    if all(isinstance(v, str) for v in values):
        return models.MatchAny(any=[str(v) for v in values])
    if all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        return models.MatchAny(any=[int(v) for v in values])
    raise ValueError("MatchAny with several values takes only strings or only integers")
