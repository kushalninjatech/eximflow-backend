# 0009 · Identity resolution, request transactions and reliability plumbing

- Status: accepted
- Date: 2026-12-01

## Decisions

1. **Global identity tables.** `tenants`, `users`, `auth_identities` have no `tenant_id` and no RLS: they are how a request finds its tenant. The app role may read/insert/update them. Every other table is tenant-scoped with forced RLS. A test discovers every table from the live schema and fails if one has `tenant_id` without forced RLS + the policy, or has no `tenant_id` and isn't declared global/reference.
2. **Token → tenant.** The auth provider proves identity (OIDC JWT; Clerk `o.id`/`org_id` claims, ADR 0004). `AuthService.resolve` maps (provider, subject) → user via `auth_identities`, the org claim → tenant via `tenants.external_org_id`, then reads the membership inside that tenant's RLS session. Unknown subject → 401; unknown/suspended workspace, missing or disabled membership → 403. Roles and permissions come from our DB (`app/core/permissions.py`), never from token claims.
3. **One transaction per request, committed before the response.** `get_db` opens `tenant_session` and is used with `Depends(..., scope="function")`, so the commit happens when the endpoint returns and before the response is sent. A failed commit is an error response, not a 2xx.
4. **Optimistic concurrency is mandatory on versioned resources.** `PATCH`/`DELETE` without `If-Match` → 428; stale ETag → 412 with the current version in `details`.
5. **Idempotency-Key** on creates: stored per tenant for 24 h with a request hash; same key + same body replays the stored response, same key + different body → 409.
6. **Cross-tenant due-work lookups** (timers, outbox) go through two `SECURITY DEFINER` functions owned by `eximflow_scheduler` (NOLOGIN, BYPASSRLS) that return tenant ids only, never row contents. Beat fans out one task per tenant, which then works inside that tenant's RLS session with `FOR UPDATE SKIP LOCKED`.
7. **Partitioned append-only tables** (`audit_log`, `domain_events`) are `PARTITION BY RANGE (created_at)` with a DEFAULT partition; monthly partitions are created by a maintenance job (M12). Partitions are never granted to the app role, so queries always go through the parent and its RLS.
8. **Integrity errors** that slip past service pre-checks (races) are returned as 409 problem+json, never 500.
