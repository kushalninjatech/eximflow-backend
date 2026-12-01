# 0006 · Database conventions

- Status: accepted
- Date: 2026-12-01

## Decision

1. **No Postgres enum types.** Enumerations are `text` + `CHECK (col IN (...))`, mirrored by Python `StrEnum`s. Adding a value is a plain migration; no `ALTER TYPE` inside transactions.
2. **RLS forced.** Every tenant table: `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` + policy `tenant_id = current_setting('app.tenant_id', true)::uuid`. Tables are owned by `eximflow_owner` (migrations only). The app connects as `eximflow_app` (no `BYPASSRLS`, not owner). Without `app.tenant_id` set, tenant tables return zero rows.
3. **`SET LOCAL` per transaction.** Every unit of work runs inside `tenant_session(ctx)`, which begins a transaction and sets `app.tenant_id` (and `app.user_id`) with `set_config(..., true)`. Compatible with PgBouncer transaction pooling.
4. **IDs:** UUIDv7 generated in the app.
5. **Columns:** `created_at`, `updated_at` (`timestamptz`, UTC), `created_by`, `updated_by`; `deleted_at` where users can delete; `version int` on mutable aggregates for optimistic concurrency.
6. **Money:** `NUMERIC(18,4)` + `char(3)` currency. **Quantities:** value + unit code (UN/ECE Rec 20).
7. **Large append-only tables** (`messages`, `domain_events`, `llm_calls`, `ai_runs`, `audit_log`) are range-partitioned by month from their first migration.
8. **Migrations** are generated after merging parallel work, so the Alembic history stays linear (one head).
