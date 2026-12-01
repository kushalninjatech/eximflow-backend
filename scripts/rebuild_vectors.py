"""Rebuild Qdrant from Postgres (ADR 0005: vectors are derived data). docs/runbooks/qdrant-rebuild.md

uv run python scripts/rebuild_vectors.py            # every active tenant
uv run python scripts/rebuild_vectors.py <tenant>   # one tenant

Creates missing collections, re-indexes every live product of each tenant (idempotent upserts by
product id) and marks confirmed memories unindexed so the nightly memory scan (or
`eximflow.memory.nightly_tenant`) re-adds them. Each tenant in its own RLS transaction.
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from sqlalchemy import select, update

from app.clients.embeddings.factory import get_embeddings
from app.clients.vectors.factory import get_vector_store
from app.core.config import get_settings
from app.core.constants import ActorType, TenantStatus
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, system_session, tenant_session
from app.db.vectors import VectorRepository, ensure_vector_collections
from app.models.memory import MemoryItem
from app.models.product import Product
from app.models.tenant import Tenant
from app.repositories.intake import IntakeLookupRepository
from app.services.product_index_service import ProductIndexService


async def main(only: str | None = None) -> None:
    store = get_vector_store()
    await ensure_vector_collections(store, dense_size=get_settings().embedding_dimensions)
    products = ProductIndexService(VectorRepository(store), get_embeddings())
    async with system_session(SessionFactory) as s:
        stmt = select(Tenant.id).where(Tenant.status == TenantStatus.ACTIVE.value)
        tenants = list((await s.execute(stmt)).scalars())
    if only is not None:
        tenants = [t for t in tenants if t == uuid.UUID(only)]
    for tenant_id in tenants:
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, SessionFactory) as s:
            ids = list(
                (await s.execute(select(Product.id).where(Product.archived_at.is_(None)))).scalars()
            )
            items = await IntakeLookupRepository(s).products(ids)
            memories = await s.execute(
                update(MemoryItem)
                .where(MemoryItem.status == "confirmed")
                .values(indexed_at=None)
                .returning(MemoryItem.id)
            )
            n_memories = len(memories.all())
        for item in items:
            await products.index(ctx, item)
        print(f"{tenant_id}: {len(items)} products indexed, {n_memories} memories queued")
    await store.close()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:2]))
