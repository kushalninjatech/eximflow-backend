"""VectorRepository against a real Qdrant: tenant A never sees tenant B (ADR 0005)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from qdrant_client import AsyncQdrantClient

from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.embeddings.sparse import encode_sparse
from app.clients.vectors.qdrant import QdrantStore
from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.db.vectors import (
    VectorCollection,
    VectorRecord,
    VectorRepository,
    ensure_vector_collections,
)

DIMS = 16
EMB = FakeEmbeddings(dimensions=DIMS)


def rec(text: str, **payload: str) -> VectorRecord:
    return VectorRecord(
        id=uuid.uuid4(),
        dense=EMB.vector(text),
        sparse=encode_sparse(text),
        payload={"text": text, **payload},
    )


@pytest.fixture(scope="module")
async def store(stack_settings: Settings) -> AsyncIterator[QdrantStore]:
    s = QdrantStore(stack_settings)
    await ensure_vector_collections(s, dense_size=DIMS)
    await ensure_vector_collections(s, dense_size=DIMS)  # idempotent
    yield s
    await s.close()


@pytest.fixture
def repo(store: QdrantStore) -> VectorRepository:
    return VectorRepository(store)


async def test_collections_have_a_tenant_optimised_index(
    stack_settings: Settings, store: QdrantStore
) -> None:
    client = AsyncQdrantClient(url=stack_settings.qdrant_url)
    try:
        for coll in VectorCollection:
            info = await client.get_collection(coll.value)
            tenant_index = info.payload_schema["tenant_id"]
            assert tenant_index.params is not None
            assert getattr(tenant_index.params, "is_tenant", False) is True
            assert info.config.hnsw_config.payload_m == 16
            assert info.config.hnsw_config.m == 0
    finally:
        await client.close()


@pytest.mark.parametrize("collection", list(VectorCollection))
async def test_tenant_a_never_sees_tenant_b_points(
    collection: VectorCollection,
    repo: VectorRepository,
    tenant_a: TenantContext,
    tenant_b: TenantContext,
) -> None:
    a = [rec("cumin seeds 500 kg CIF Hamburg"), rec("turmeric fingers invoice")]
    b = [rec("cumin seeds 500 kg CIF Hamburg"), rec("bank change request urgent")]
    await repo.upsert(tenant_a, collection, a)
    await repo.upsert(tenant_b, collection, b)

    a_ids = {r.id for r in a}
    for query in ("cumin seeds", "bank change request", "turmeric"):
        dense = await repo.search(tenant_a, collection, dense=EMB.vector(query), limit=100)
        hybrid = await repo.search(
            tenant_a, collection, dense=EMB.vector(query), sparse=encode_sparse(query), limit=100
        )
        assert {h.id for h in dense} <= a_ids
        assert {h.id for h in hybrid} <= a_ids
        assert all(h.payload["tenant_id"] == str(tenant_a.tenant_id) for h in dense + hybrid)
    assert await repo.count(tenant_a, collection) == 2
    assert await repo.count(tenant_b, collection) == 2


async def test_upsert_cannot_overwrite_another_tenants_point(
    repo: VectorRepository, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    coll = VectorCollection.MEMORIES
    b = rec("Rhein Chemie wants one combined PDF", status="confirmed")
    await repo.upsert(tenant_b, coll, [b])

    hijack = VectorRecord(
        id=b.id, dense=EMB.vector("evil"), payload={"text": "evil", "status": "confirmed"}
    )
    await repo.upsert(tenant_a, coll, [hijack])

    (hit,) = await repo.search(tenant_b, coll, dense=EMB.vector("combined PDF"), limit=5)
    assert hit.id == b.id
    assert hit.payload["text"] == b.payload["text"]
    assert await repo.count(tenant_a, coll) == 0


async def test_delete_is_tenant_scoped(
    repo: VectorRepository, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    coll = VectorCollection.PRODUCTS
    b = rec("basmati rice 1121")
    await repo.upsert(tenant_b, coll, [b])
    await repo.delete(tenant_a, coll, [b.id])
    assert await repo.count(tenant_b, coll) == 1
    await repo.delete(tenant_b, coll, [b.id])
    assert await repo.count(tenant_b, coll) == 0


async def test_filtered_and_hybrid_search(repo: VectorRepository, tenant_a: TenantContext) -> None:
    coll = VectorCollection.DOCUMENT_CHUNKS
    target = rec("BL draft container MSCU1234565 consignee Busan Textile", document_type="bl")
    noise = [rec(f"commercial invoice line {i}", document_type="invoice") for i in range(6)]
    await repo.upsert(tenant_a, coll, [*noise, target])

    filtered = await repo.search(
        tenant_a, coll, dense=EMB.vector("invoice"), filters={"document_type": "bl"}, limit=10
    )
    assert [h.id for h in filtered] == [target.id]
    hybrid = await repo.search(
        tenant_a, coll, dense=EMB.vector("container"), sparse=encode_sparse("MSCU1234565"), limit=3
    )
    assert hybrid[0].id == target.id
    assert await repo.count(tenant_a, coll, {"document_type": ["bl", "invoice"]}) == 7
