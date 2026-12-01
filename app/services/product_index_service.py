"""The `products` vector collection: index on create/update/delete, search for RFQ matching
(ADR 0014, 0050).

Indexing runs from a `products.index` timer that the product write scheduled in its own
transaction, so an index update is never lost and never runs for a rolled-back write; the handler
is idempotent (upsert by product id, delete when the product is gone). Postgres stays the source of
truth; every call goes through `VectorRepository` with the tenant context (hard rule 1).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.clients.embeddings.base import EmbeddingDocument, EmbeddingProvider
from app.clients.embeddings.sparse import encode_sparse
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.vectors import VectorCollection, VectorRecord, VectorRepository
from app.repositories.intake import CatalogueItem

log = get_logger("products.index")

SEARCH_LIMIT = 5


@dataclass(frozen=True, slots=True)
class ProductHit:
    product_id: uuid.UUID
    score: float


def product_text(p: CatalogueItem) -> str:
    parts = [p.sku, p.name, p.category]
    if p.hs_code:
        parts.append(f"HS {p.hs_code}")
    if p.default_packing:
        parts.append(p.default_packing)
    if p.description:
        parts.append(p.description)
    for key, value in sorted(p.attributes.items()):
        if isinstance(value, str | int | float):
            parts.append(f"{key}: {value}")
    return " | ".join(parts)[:4000]


class ProductIndexService:
    def __init__(self, vectors: VectorRepository, embeddings: EmbeddingProvider) -> None:
        self._vectors = vectors
        self._embeddings = embeddings

    async def index(self, ctx: TenantContext, product: CatalogueItem) -> None:
        text = product_text(product)
        (dense,) = await self._embeddings.embed_documents(
            [EmbeddingDocument(text=text, title=product.name)]
        )
        await self._vectors.upsert(
            ctx,
            VectorCollection.PRODUCTS,
            [
                VectorRecord(
                    id=product.id,
                    dense=dense,
                    sparse=encode_sparse(text),
                    payload={
                        "product_id": str(product.id),
                        "hs_code": product.hs_code or "",
                        "status": "active",
                        "version": product.version,
                    },
                )
            ],
        )

    async def remove(self, ctx: TenantContext, product_id: uuid.UUID) -> None:
        await self._vectors.delete(ctx, VectorCollection.PRODUCTS, [product_id])

    async def search(
        self, ctx: TenantContext, text: str, *, limit: int = SEARCH_LIMIT
    ) -> list[ProductHit]:
        """Dense (cosine) search: its scores are comparable across queries, so a fixed threshold
        means something. Exact SKU/name matches are handled before this, deterministically."""
        if not text.strip():
            return []
        dense = await self._embeddings.embed_query(text)
        hits = await self._vectors.search(
            ctx, VectorCollection.PRODUCTS, dense=dense, filters={"status": "active"}, limit=limit
        )
        out: list[ProductHit] = []
        for hit in hits:
            raw = hit.payload.get("product_id")
            try:
                pid = uuid.UUID(str(raw)) if raw else hit.id
            except ValueError:
                continue
            out.append(ProductHit(pid, float(hit.score)))
        return out
