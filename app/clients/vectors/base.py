"""Vector store interface (ADR 0005). Vendor-free.

Only `app.db.vectors.VectorRepository` calls a `VectorStore`. Every data method takes the tenant id
and the implementation adds it to the filter (reads, deletes, counts) and to the payload (writes),
so even a store-level caller can't reach another tenant's points. Collections hold a named dense
vector (`dense`) and a named sparse vector (`sparse`, server-side IDF) for hybrid search.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

type PayloadValue = str | int | float | bool | list[str] | list[int] | None

TENANT_KEY = "tenant_id"
DENSE = "dense"
SPARSE = "sparse"


@dataclass(frozen=True, slots=True)
class SparseVector:
    indices: tuple[int, ...]
    values: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.indices) != len(self.values):
            raise ValueError("sparse vector indices and values differ in length")


@dataclass(frozen=True, slots=True)
class VectorPoint:
    id: uuid.UUID
    dense: Sequence[float]
    payload: Mapping[str, PayloadValue] = field(default_factory=dict)
    sparse: SparseVector | None = None


@dataclass(frozen=True, slots=True)
class MatchAny:
    """Payload condition: `key` equals one of `values`."""

    key: str
    values: tuple[str | int | bool, ...]


@dataclass(frozen=True, slots=True)
class VectorHit:
    id: uuid.UUID
    score: float
    payload: Mapping[str, PayloadValue]


class VectorStore(Protocol):
    async def ping(self) -> None: ...

    async def close(self) -> None: ...

    async def ensure_collection(
        self, name: str, *, dense_size: int, keyword_indexes: Sequence[str] = ()
    ) -> None: ...

    async def upsert(
        self, name: str, tenant_id: uuid.UUID, points: Sequence[VectorPoint]
    ) -> None: ...

    async def query(
        self,
        name: str,
        tenant_id: uuid.UUID,
        *,
        dense: Sequence[float],
        sparse: SparseVector | None = None,
        conditions: Sequence[MatchAny] = (),
        limit: int = 10,
    ) -> list[VectorHit]: ...

    async def delete(self, name: str, tenant_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> None: ...

    async def delete_tenant(self, name: str, tenant_id: uuid.UUID) -> None:
        """Every point of one tenant in `name` (workspace deletion, ADR 0068). A missing collection
        is not an error."""
        ...

    async def count(
        self, name: str, tenant_id: uuid.UUID, conditions: Sequence[MatchAny] = ()
    ) -> int: ...


def tenant_payload(
    tenant_id: uuid.UUID, payload: Mapping[str, PayloadValue]
) -> dict[str, PayloadValue]:
    """The stored payload: the caller's keys plus the tenant id, which always wins."""
    return {**payload, TENANT_KEY: str(tenant_id)}
