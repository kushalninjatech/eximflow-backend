"""In-memory `VectorStore` with the same tenant rules as Qdrant (cosine dense, dot sparse, RRF)."""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.clients.vectors.base import (
    TENANT_KEY,
    MatchAny,
    PayloadValue,
    SparseVector,
    VectorHit,
    VectorPoint,
    tenant_payload,
)

RRF_K = 60


@dataclass
class _Stored:
    dense: list[float]
    sparse: SparseVector | None
    payload: dict[str, PayloadValue]


@dataclass
class _Collection:
    dense_size: int
    keyword_indexes: set[str] = field(default_factory=set)
    points: dict[uuid.UUID, _Stored] = field(default_factory=dict)


class FakeVectorStore:
    def __init__(self) -> None:
        self.healthy = True
        self.collections: dict[str, _Collection] = {}

    async def ping(self) -> None:
        if not self.healthy:
            raise ConnectionError("fake vector store is down")

    async def close(self) -> None:
        return None

    def _get(self, name: str) -> _Collection:
        try:
            return self.collections[name]
        except KeyError:
            raise ValueError(f"collection {name!r} does not exist") from None

    async def ensure_collection(
        self, name: str, *, dense_size: int, keyword_indexes: Sequence[str] = ()
    ) -> None:
        coll = self.collections.setdefault(name, _Collection(dense_size))
        coll.keyword_indexes.update(keyword_indexes)

    async def upsert(self, name: str, tenant_id: uuid.UUID, points: Sequence[VectorPoint]) -> None:
        coll = self._get(name)
        for p in points:
            if len(p.dense) != coll.dense_size:
                raise ValueError("dense vector has the wrong dimension")
            existing = coll.points.get(p.id)
            # Qdrant's `update_filter`: a point owned by another tenant is left untouched.
            if existing is not None and existing.payload.get(TENANT_KEY) != str(tenant_id):
                continue
            coll.points[p.id] = _Stored(
                list(p.dense), p.sparse, tenant_payload(tenant_id, p.payload)
            )

    def _visible(
        self, coll: _Collection, tenant_id: uuid.UUID, conditions: Sequence[MatchAny]
    ) -> dict[uuid.UUID, _Stored]:
        for c in conditions:
            if c.key == TENANT_KEY:
                raise ValueError("tenant_id is set by the store, never by a caller")
        return {
            pid: s
            for pid, s in coll.points.items()
            if s.payload.get(TENANT_KEY) == str(tenant_id)
            and all(s.payload.get(c.key) in c.values for c in conditions)
        }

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
        visible = self._visible(self._get(name), tenant_id, conditions)
        dense_rank = sorted(visible, key=lambda pid: -_cosine(dense, visible[pid].dense))
        if sparse is None:
            return [
                VectorHit(pid, _cosine(dense, visible[pid].dense), dict(visible[pid].payload))
                for pid in dense_rank[:limit]
            ]
        sparse_rank = sorted(
            (pid for pid in visible if _dot(sparse, visible[pid].sparse) > 0),
            key=lambda pid: -_dot(sparse, visible[pid].sparse),
        )
        fused: dict[uuid.UUID, float] = {}
        for ranking in (dense_rank, sparse_rank):
            for rank, pid in enumerate(ranking):
                fused[pid] = fused.get(pid, 0.0) + 1.0 / (RRF_K + rank + 1)
        best = sorted(fused, key=lambda pid: -fused[pid])[:limit]
        return [VectorHit(pid, fused[pid], dict(visible[pid].payload)) for pid in best]

    async def delete(self, name: str, tenant_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> None:
        coll = self._get(name)
        visible = self._visible(coll, tenant_id, ())
        for pid in ids:
            if pid in visible:
                del coll.points[pid]

    async def delete_tenant(self, name: str, tenant_id: uuid.UUID) -> None:
        coll = self.collections.get(name)
        if coll is None:
            return
        for pid in list(self._visible(coll, tenant_id, ())):
            del coll.points[pid]

    async def count(
        self, name: str, tenant_id: uuid.UUID, conditions: Sequence[MatchAny] = ()
    ) -> int:
        return len(self._visible(self._get(name), tenant_id, conditions))


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def _dot(a: SparseVector, b: SparseVector | None) -> float:
    if b is None:
        return 0.0
    weights = dict(zip(b.indices, b.values, strict=True))
    return sum(v * weights.get(i, 0.0) for i, v in zip(a.indices, a.values, strict=True))
