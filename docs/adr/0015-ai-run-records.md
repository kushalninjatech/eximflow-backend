# 0015 · AI run records: `ai_runs` and `llm_calls`

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0006, BUILD_PROMPT §4 (`agent_runs` → `ai_runs`), §7, §14

## Decision

1. **One `ai_runs` row per router run and one `llm_calls` row per provider call.** That includes
   validation retries, fallbacks, second opinions, refusals and failures.
   - An `ai_runs` row stores the workflow, node, task, tier, model, provider, prompt id, version and
     SHA-256, input refs, output (jsonb), tokens in four buckets, cost, latency, attempts, status,
     reason, error, trace id and shipment.
   - An `llm_calls` row stores the run id, attempt number, purpose, status, tokens, cost, latency,
     provider request id, error and trace id.
2. **No message or document content in these tables.** `input_refs` holds ids and hashes only.
   `output` is the validated typed output.
3. **Partitioned by month on `created_at`** (ADR 0006).
   - The primary key is `(id, created_at)`. `llm_calls.ai_run_id` is indexed but is not a foreign
     key, because a foreign key into a partitioned parent would need its partition key too.
     `AIRunService` always writes the run before its calls.
   - A `DEFAULT` partition catches rows outside the created range, so an insert never fails.
   - Partitions are created by `ensure_ai_log_partitions(from date, months int)`. It is a
     `SECURITY DEFINER` function owned by the migration role, whitelisted to these two tables and
     capped at 24 months. Only the app role may execute it, so a scheduled task can add next months'
     partitions without the app role owning DDL.
   - The migration creates partitions for 2026-11 through 2028-01.
   - **Open item:** schedule `AIRunService.ensure_partitions` monthly in RedBeat.
4. **RLS.** Each parent gets `tenant_rls_sql`. Every partition also gets ENABLE and FORCE row-level
   security plus the same policy, but no grants. The app role can reach rows only through the
   parents, and even the owner can't read a partition directly without a tenant.
5. **Cost precision.** `cost_usd` is `NUMERIC(18,8)` in USD. A classification call costs fractions
   of a cent, which the general money type `NUMERIC(18,4)` would round to zero. These are internal
   metering values, not customer money; anything billed to a customer converts to `NUMERIC(18,4)`
   plus a currency.
6. **Statuses.** These are `text` + CHECK constraints mirroring `AIRunStatus` and `LLMCallStatus`.
   Runs: `running`, `succeeded`, `needs_review`, `deferred`, `failed`. Calls: `ok`,
   `invalid_output`, `unavailable`, `rejected`, `refused`.
7. **Separate writes.** Each record is written in its own short tenant transaction, so the record of
   what was spent survives a failing workflow.
