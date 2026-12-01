# Rebuild Qdrant from Postgres

Qdrant holds only derived data (ADR 0005): product vectors and confirmed memories (document and
message chunk collections are reserved). Postgres is the source of truth, so a lost or corrupt
Qdrant is rebuilt, not restored.

## When

Qdrant data lost, a collection corrupt, an embedding model/dimension change
(`EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`), or moving a tenant to another cell.

## Steps

1. Qdrant up and empty (or the bad collection deleted):
   ```bash
   curl -s localhost:6333/collections | jq .
   curl -s -X DELETE localhost:6333/collections/products     # only the broken one
   ```
   For a dimension change, delete every collection first.
2. Rebuild (creates missing collections, re-indexes all live products per tenant, marks confirmed
   memories for re-indexing):
   ```bash
   uv run python scripts/rebuild_vectors.py              # or: ... rebuild_vectors.py <tenant uuid>
   # in a container: docker compose --profile app run --rm api python scripts/rebuild_vectors.py
   ```
   It needs the embedding provider (`EMBEDDING_PROVIDER`, `GOOGLE_API_KEY`); budget the cost.
3. Memories are re-added by the nightly memory scan (500 per tenant per run). To do it now for one
   tenant:
   ```bash
   celery -A app.workers.celery_app call eximflow.memory.nightly_tenant \
     --kwargs '{"tenant_ctx": {"tenant_id": "<tenant uuid>", "actor_type": "system"}}'
   ```
4. Check counts against Postgres:
   ```bash
   curl -s -X POST localhost:6333/collections/products/points/count \
     -H 'content-type: application/json' \
     -d '{"exact": true, "filter": {"must": [{"key": "tenant_id", "match": {"value": "<tenant>"}}]}}'
   ```
   equals `SELECT count(*) FROM products WHERE deleted_at IS NULL` in that tenant's scope.

While Qdrant is empty, product matching and memory retrieval return nothing (drafts still work,
with fewer suggestions); nothing is wrong in Postgres.
