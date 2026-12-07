# 0457 · Workspace creation from the app

- Status: accepted
- Date: 2026-12-07
- Implements: #28 (E03); screens ACC-02 (sign-up step 2), ACC-05 (add a workspace)
- Extends: ADR 0009 (roles in our database), ADR 0037 (Clerk webhooks), ADR 0077 (memberships),
  ADR 0120 (sign-up screening), ADR 0262 (just-in-time provisioning)

## Context

A tenant appeared only when Clerk's `organization.created` webhook arrived, and its country and
currency came from the organization's `public_metadata`, which a browser can't set. Sign-up step
2 and "add a workspace" had nothing to call. The caller of a "create workspace" request has no
tenant yet, so neither `get_current_user` nor the tenant-scoped `idempotency_keys` table (RLS,
`tenant_id NOT NULL`) can serve it.

## Decision

### 1. `POST /api/v1/workspaces`

A signed-in person (a verified token, with or without an active organization; API keys refused)
sends `name`, `country` (any ISO 3166-1 alpha-2; a country without its own pack uses `_global`),
`base_currency` (ISO 4217), `trade_roles` (`exporter`, `importer`, `trader`) and optionally
`data_region`, with a required `Idempotency-Key`. The new dependency `get_signed_in_user`
resolves the person from the auth identity, else (Clerk only) through the directory and the JIT
helper `ensure_user` (ADR 0262); else 401. Limits: 5 workspaces per person per rolling 24 hours
(those with an organization plus claims still in their provider call; a claim whose provider call
failed doesn't count), counted and claimed in one transaction under the person's row lock
(`SELECT ... FOR UPDATE` on `users`) so parallel requests can't pass it together; plus the
sensitive-action limit per person per hour (fails closed). Names with URLs or HTML are refused
(422) before anything is created, as Clerk would refuse them.

### 2. Claim first, then Clerk, then activate

1. **Screen** the country (ADR 0120). A refused jurisdiction: 403 `jurisdiction_restricted`,
   logged, nothing created anywhere (Clerk is never called).
2. **Claim**: the tenant row is inserted `suspended` with `external_org_id = NULL`, so no token
   can reach it, plus `created_by_user_id`, `creation_key` and `creation_request_hash`
   (migration 0590). In one tenant transaction as the person: owner membership, audit `create`
   ("Workspace {name} created"), default legal entity, numbering defaults. A slug taken
   meanwhile is retried once with a random suffix. Before the Clerk call, on the first request
   and on every resume, a review match flags the workspace (`screening_status = review`,
   idempotent); it is still created, and is never active without its flag.
3. **Clerk** `POST /v1/organizations` with `name`, `created_by` (the person's Clerk user id) and
   `public_metadata` = `{country, base_currency, trade_roles, eximflow_tenant_id}`. No `slug`.
4. **Activate** (`activate_workspace`): sets `external_org_id`, `status = active` and emits
   `workspace.created`, only on the suspended → active transition, so exactly once.

### 3. Idempotency lives on the tenant row

The partial unique index `uq_tenants_creation_key (created_by_user_id, creation_key) WHERE
creation_key IS NOT NULL` makes retries and parallel requests converge on one claim. The same key
and body replays the 201 built from the tenant row (so it never expires); a different body is 409
`idempotency_key_reused`; a claim without organization younger than 60 seconds is 409
`workspace_creation_in_progress` (its first request is still in the Clerk call); an older one is
resumed (provisioning re-run idempotently, Clerk asked again, activated).

### 4. Webhooks adopt, never duplicate

In `ClerkSyncService._organization`, when no tenant has the organization's id and its
`public_metadata.eximflow_tenant_id` names a tenant, the webhook adopts that claim through the
same `activate_workspace`, which only ever activates a claim (`creation_key` set, suspended, no
organization). If the claimed tenant already has a different organization, nothing is
provisioned: logged `workspace_orphan_org`, answered 2xx. Clerk's `public_metadata` is writable
only from its Backend API, so it is trusted. The later `organizationMembership.created` for the
creator finds the owner membership and changes nothing; Clerk's `org:admin` never changes our
role (ADR 0009).

### 5. Status codes

401 (no token, invalid, API key, unknown person, disabled) · 403 `jurisdiction_restricted` ·
409 `region_unavailable` (a `data_region` other than this cell's region; cells are a later epic),
`workspace_limit`, `idempotency_key_reused`, `workspace_creation_in_progress` · 422 validation,
`auth_provider_refused` (Clerk 4xx) · 428 `idempotency_key_required` · 429 · 503
`auth_provider_unavailable` (Clerk unreachable, 429, 5xx, or no directory configured; retry with
the same key).

## Consequences

- A Clerk failure leaves only an unreachable suspended claim, never an active tenant without an
  organization. The rescreen job sees suspended claims (it skips only deleted tenants); flagging
  one is harmless.
- Residual case, not handled: a crash after Clerk answered and before activation, followed by a
  retry that calls Clerk again, leaves the first organization orphaned in Clerk (its webhook logs
  `workspace_orphan_org`). Orphan organizations are not deleted automatically.
- `activate_workspace` updates the tenant and appends the event in two short transactions (the
  tenant row is global, the event is tenant data); a crash between them loses the event, never
  the activation.
