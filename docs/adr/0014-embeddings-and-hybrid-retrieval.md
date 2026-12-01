# 0014 · Embeddings and hybrid retrieval

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0005, BUILD_PROMPT §11.2

## Decision

1. **Dense model: Google `gemini-embedding-2` at 768 dimensions**, behind the `EmbeddingProvider`
   port (`app/clients/embeddings/`). Settings: `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`. Sources:
   https://aistudio.google.com/docs/embeddings and google-genai 3.6.1, both verified 2026-12-01.
   - **Why this model:** it covers 100+ languages (our tenants write in English, Hindi, Arabic,
     Spanish, Chinese and more) and accepts 8,192 input tokens. We already depend on google-genai
     for Gemini, so it adds no new dependency. At 768 dimensions the service auto-normalises.
   - **Cost:** $0.20 per 1M tokens.
   - **Alternative considered:** OpenAI `text-embedding-3-small` ($0.02) is cheaper but weaker on
     multilingual retrieval.
   - **How we call it:**
     - The model takes no `task_type`. The task goes in the text instead: `task: search result |
       query: …` for queries, `title: … | text: …` for documents.
     - Several strings in one `contents` list are merged into one embedding, so each input is sent
       as its own `Content`.
2. **Sparse side: computed locally.** Tokens are NFKC-normalised and case-folded word runs, with
   character bigrams for CJK and Thai, hashed into 2^24 buckets as term frequencies. The collection's
   sparse vector uses Qdrant's `Modifier.IDF`, so the server applies IDF and scores come out BM25-like.
   This needs no extra model or service, and it matches exact identifiers (container numbers, HS
   codes, invoice numbers) that dense vectors blur.
3. **Hybrid query.** The Query API runs two `Prefetch`es, dense and sparse, and fuses them with
   `FusionQuery(fusion=RRF)`. The tenant filter is applied to each prefetch and to the fused query.
4. **Tenant partitioning (verified against qdrant-client 1.20.0 and the multitenancy guide):**
   - `tenant_id` has a keyword index with `is_tenant=True`.
   - The collection's HNSW config is `payload_m=16, m=0`, which builds per-tenant graphs and no
     global graph.
   - Writes use `upsert(update_filter=tenant)`, so a point id that belongs to another tenant is
     never overwritten.
5. **Tenant enforcement.** The `VectorStore` port takes `tenant_id` on every data method, and
   `VectorRepository` takes a `TenantContext` on every method. The tenant is enforced at both layers.
   Callers may filter only on each collection's declared payload keys and may never name
   `tenant_id` themselves. Collections: `memories`, `document_chunks`, `message_chunks`,
   `products`. `document_pages` (multivector) arrives with M4.

## Consequences

- Changing the embedding model or dimension means new collections plus a re-index from Postgres,
  which is the source of truth.
- The hashed sparse vectors have no vocabulary to maintain. Hash collisions at 2^24 buckets are
  negligible at our scale.
