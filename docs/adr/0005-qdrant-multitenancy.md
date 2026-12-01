# 0005 · Qdrant for vectors, tenant-partitioned collections

- Status: accepted
- Date: 2026-12-01

## Context

pgvector was considered (RLS for free, one fewer system). Qdrant was kept for search speed, quantization (scalar / binary / product), hybrid dense + sparse search, and multivector support (late-interaction retrieval over page images for scanned trade documents).

## Decision

- One collection per data kind, shared by all tenants in a cell: `memories`, `document_chunks`, `document_pages` (multivector), `message_chunks`, `products`.
- Every point's payload has `tenant_id`, indexed as the tenant partition key (Qdrant's tenant-optimised payload index; exact flag verified against the pinned client version in M3).
- Only `eximflow.db.vectors.VectorRepository` talks to Qdrant. Its methods take a `TenantContext` and always add `tenant_id` to the filter; there is no method without it.
- Postgres is the source of truth. Indexing is driven by outbox events, so Qdrant can be rebuilt from Postgres at any time.
- Isolation test: for each collection, write points for two tenants and assert that every repository query as tenant A returns nothing of tenant B.
