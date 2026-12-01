"""VectorRepository over the in-memory store: tenant forcing, filters, hybrid search."""

from __future__ import annotations

import uuid

import pytest

from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.embeddings.sparse import encode_sparse
from app.clients.vectors.base import SparseVector, VectorPoint
from app.clients.vectors.fake import FakeVectorStore
from app.core.tenancy import TenantContext
from app.db.vectors import (
    COLLECTIONS,
    VectorCollection,
    VectorRecord,
    VectorRepository,
    ensure_vector_collections,
)

EMB = FakeEmbeddings(dimensions=16)
DOCS = VectorCollection.DOCUMENT_CHUNKS


def rec(text: str, **payload: str) -> VectorRecord:
    return VectorRecord(
        id=uuid.uuid4(),
        dense=EMB.vector(text),
        sparse=encode_sparse(text),
        payload={"text": text, **payload},
    )


@pytest.fixture
async def repo() -> VectorRepository:
    store = FakeVectorStore()
    await ensure_vector_collections(store, dense_size=16)
    return VectorRepository(store)


async def test_collections_are_created_with_their_filter_indexes() -> None:
    store = FakeVectorStore()
    await ensure_vector_collections(store, dense_size=16)
    assert set(store.collections) == {c.value for c in VectorCollection}
    for coll, spec in COLLECTIONS.items():
        assert store.collections[coll.value].keyword_indexes == set(spec.filter_keys)


@pytest.mark.parametrize("collection", list(VectorCollection))
async def test_tenant_a_never_sees_tenant_b(
    collection: VectorCollection,
    repo: VectorRepository,
    tenant_a: TenantContext,
    tenant_b: TenantContext,
) -> None:
    a, b = rec("cumin seeds invoice"), rec("cumin seeds invoice")
    await repo.upsert(tenant_a, collection, [a])
    await repo.upsert(tenant_b, collection, [b])

    hits = await repo.search(tenant_a, collection, dense=EMB.vector("cumin seeds"), limit=10)
    hybrid = await repo.search(
        tenant_a, collection, dense=EMB.vector("cumin"), sparse=encode_sparse("cumin"), limit=10
    )

    assert [h.id for h in hits] == [a.id]
    assert [h.id for h in hybrid] == [a.id]
    assert all(h.payload["tenant_id"] == str(tenant_a.tenant_id) for h in hits + hybrid)
    assert await repo.count(tenant_a, collection) == 1


async def test_delete_only_touches_own_points(
    repo: VectorRepository, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    b = rec("bill of lading")
    await repo.upsert(tenant_b, DOCS, [b])
    await repo.delete(tenant_a, DOCS, [b.id])
    assert await repo.count(tenant_b, DOCS) == 1
    await repo.delete(tenant_b, DOCS, [b.id])
    assert await repo.count(tenant_b, DOCS) == 0


async def test_upsert_cannot_overwrite_another_tenants_point(
    repo: VectorRepository, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    b = rec("original")
    await repo.upsert(tenant_b, DOCS, [b])
    hijack = VectorRecord(id=b.id, dense=EMB.vector("evil"), payload={"text": "evil"})
    await repo.upsert(tenant_a, DOCS, [hijack])
    (hit,) = await repo.search(tenant_b, DOCS, dense=EMB.vector("original"))
    assert hit.payload["text"] == "original"
    assert await repo.count(tenant_a, DOCS) == 0


async def test_payload_tenant_must_match_context(
    repo: VectorRepository, tenant_a: TenantContext, tenant_b: TenantContext
) -> None:
    bad = VectorRecord(
        id=uuid.uuid4(), dense=EMB.vector("x"), payload={"tenant_id": str(tenant_b.tenant_id)}
    )
    with pytest.raises(ValueError, match="does not match"):
        await repo.upsert(tenant_a, DOCS, [bad])
    same = VectorRecord(
        id=uuid.uuid4(), dense=EMB.vector("x"), payload={"tenant_id": str(tenant_a.tenant_id)}
    )
    await repo.upsert(tenant_a, DOCS, [same])


async def test_filters_are_whitelisted_and_never_name_the_tenant(
    repo: VectorRepository, tenant_a: TenantContext
) -> None:
    await repo.upsert(
        tenant_a, DOCS, [rec("bl", document_type="bl"), rec("ci", document_type="invoice")]
    )
    hits = await repo.search(
        tenant_a, DOCS, dense=EMB.vector("bl"), filters={"document_type": "bl"}
    )
    assert [h.payload["document_type"] for h in hits] == ["bl"]
    many = await repo.search(
        tenant_a, DOCS, dense=EMB.vector("x"), filters={"document_type": ["bl", "invoice"]}
    )
    assert len(many) == 2
    assert await repo.count(tenant_a, DOCS, {"document_type": "invoice"}) == 1
    with pytest.raises(ValueError, match="tenant context"):
        await repo.search(tenant_a, DOCS, dense=EMB.vector("x"), filters={"tenant_id": "other"})
    with pytest.raises(ValueError, match="not a filter key"):
        await repo.search(tenant_a, DOCS, dense=EMB.vector("x"), filters={"text": "bl"})
    with pytest.raises(ValueError, match="no values"):
        await repo.search(tenant_a, DOCS, dense=EMB.vector("x"), filters={"document_type": []})


@pytest.mark.parametrize("limit", [0, 101])
async def test_limit_is_bounded(
    limit: int, repo: VectorRepository, tenant_a: TenantContext
) -> None:
    with pytest.raises(ValueError, match="limit"):
        await repo.search(tenant_a, DOCS, dense=EMB.vector("x"), limit=limit)


async def test_hybrid_search_finds_exact_identifiers(
    repo: VectorRepository, tenant_a: TenantContext
) -> None:
    target = rec("container MSCU1234565 rolled to next vessel")
    others = [rec(f"generic shipping update number {i}") for i in range(5)]
    await repo.upsert(tenant_a, VectorCollection.MESSAGE_CHUNKS, [*others, target])

    hits = await repo.search(
        tenant_a,
        VectorCollection.MESSAGE_CHUNKS,
        dense=EMB.vector("where is MSCU1234565"),
        sparse=encode_sparse("MSCU1234565"),
        limit=3,
    )
    assert hits[0].id == target.id


async def test_fake_store_validates_shapes(tenant_a: TenantContext) -> None:
    store = FakeVectorStore()
    with pytest.raises(ValueError, match="does not exist"):
        await store.count("nope", tenant_a.tenant_id)
    await store.ensure_collection("c", dense_size=2)
    with pytest.raises(ValueError, match="dimension"):
        await store.upsert("c", tenant_a.tenant_id, [VectorPoint(uuid.uuid4(), [1.0, 0.0, 0.0])])
    with pytest.raises(ValueError, match="differ"):
        SparseVector((1, 2), (1.0,))
    store.healthy = False
    with pytest.raises(ConnectionError):
        await store.ping()
