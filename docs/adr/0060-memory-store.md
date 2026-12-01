# 0060 · Memory store: proposed until confirmed, hybrid retrieval, nightly consolidation

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §11.1-11.2, §16 M11; extends ADR 0005, 0014

## Decision

1. **`memory_items`** (tenant RLS): scope `tenant|party|product|lane|user` (`scope_id` for row scopes,
   `scope_key` like `INNSA-DEHAM` for lanes, enforced by CHECKs), kind `fact|preference|procedure`, text,
   `structured` jsonb, status `proposed|confirmed|rejected|expired`, source, provenance (array of
   `{kind, ref, summary, at}`), confidence, validity dates, Qdrant point id, `dedupe_key` (unique per
   tenant), the approval that asks about it, and consolidation fields (`merged_into_id`,
   `conflicts_with_ids`, `needs_review`).
2. **The confirmation gate.** Only `confirmed` items are used. Only confirmed items are indexed, and
   every vector hit is re-checked in Postgres (status, validity window, scope) before use. Proposed
   memories never reach a prompt, a tool result or a citation (tested end to end).
3. **Deciding.** `POST /memory/{id}/confirm|reject` (master:write) or the `confirm_memory` approval
   Purser creates; deciding on one screen settles the other. `GET /parties/{id}/memory` serves the
   "Learned from your history" panel, `GET /memory?status=proposed` the Automations one.
4. **Retrieval** (`MemoryService.retrieve`): hybrid dense + sparse RRF search in the `memories`
   collection through `VectorRepository` (tenant forced), filtered on `status=confirmed` and optional
   scopes, then the Postgres gate. Without an embedding provider, or if Qdrant fails, it falls back to
   Postgres (newest confirmed in scope). Purser gets the top 8 relevant confirmed memories as trusted
   context and may cite them as `[[memory:id]]`; `get_party` returns the party's confirmed facts.
5. **Indexing.** On confirmation, synchronously (a failure is logged; a point whose confirmation rolls
   back is harmless because of the Postgres gate). The nightly consolidation re-indexes anything
   confirmed with `indexed_at IS NULL`, so the index can always be rebuilt from Postgres.
6. **Consolidation** (nightly, `eximflow.memory.nightly_*`, 02:30 UTC, one task per active tenant):
   expire confirmed items past `valid_to` and proposals undecided for 90 days; merge duplicates (same
   scope and kind, same normalised text or same structured field/value) into the oldest confirmed item,
   merging provenance; flag contradictions (same scope and structured field, different value) on both
   items and emit `memory.contradiction` so a person picks one. It is idempotent.
