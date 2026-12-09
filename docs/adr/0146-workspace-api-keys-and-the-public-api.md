# 0146 · Workspace API keys and the public API

- Status: accepted
- Date: 2026-12-02
- Extends: ADR 0009 (identity), 0065 (OpenAPI contract), 0066 (rate limits), 0115 (Tally bridge
  keys: same key design), 0145 (field policy), 0210 (MCP grants)
- Implements: Build Map row 23 (public API), BUILD_PLAN P1-W1 `platform-access`

## Context

Customers want their ERP, BI and scripts to read and write EximFlow data. That needs credentials
that are not a person's sign-in, can be limited and revoked, and never see more than the person
who set them up. The Tally bridge (ADR 0115) already has hashed, rotatable, per-tenant keys; a
second design would double the attack surface to review.

## Decision

1. **Same key design as the Tally bridge.** `efk_<key_id>.<secret>`: 80-bit public id (lists,
   logs, the lookup) and 256-bit secret, shown once; the database keeps only the SHA-256 of the
   whole token, compared with `hmac.compare_digest`. The `efk_` prefix lets secret scanners and the
   API recognise a key without trying to verify it as a JWT. No `Idempotency-Key` on create or
   rotate: a stored replay would have to keep the token.
2. **A key acts for a member.** Every key names a member (default: its creator). At each request
   its principal is that member with permissions = member's ∩ the key's scopes, and the member's
   own field policy (hidden fields never shrink through a key, ADR 0145). Writes are audited as the
   member; `api_key_requests` ties each request id to the key. A key can only be made for a member
   whose access is within the creator's; removing a member revokes their keys, and a key whose
   member is inactive is refused. This is the same shape as ADR 0210's MCP grants (per member,
   ∩ scopes), so AG4 reuses `key_policy` / `AccessPolicy.narrow`.
3. **Scopes** per resource and read/write (`shipments:read|write`, `orders:read|write`,
   `parties:read|write`, `products:read|write`, `documents:read`, `invoices:read`,
   `payments:read`, `reference:read`). Each grants at most a permission set; read scopes never
   grant writes; no scope grants management, approvals, bank or money-movement permissions.
4. **The public API is the same contract, a subset of it.** `app/core/public_api.py` maps
   operation ids (ADR 0065) to the scope each needs. Those operations carry `x-public: true` and
   `x-api-scope` in the OpenAPI document and offer the `ApiKey` bearer scheme;
   `make openapi-public` exports only them and the schemas they reach. A key calling any other
   operation gets 403 `api_key_route_not_public` whatever its scopes; one lacking the scope gets
   403 `api_key_scope_missing` (with the scope). Keys, roles, members, webhooks, approvals,
   messages and money movements are never public.
5. **Authentication** (`ApiKeyAuthenticator`, before any tenant is known): the key id finds its
   workspace through `tenant_for_api_key(text)`, a SECURITY DEFINER function owned by the
   scheduler role that returns a tenant id only (ADR 0009 §6); the hash, status, expiry, the
   member and the workspace's status are checked inside the tenant's RLS transaction. Unknown,
   revoked, expired, other-workspace and orphaned keys all answer 401 (and count towards the
   per-IP sign-in failure limit, ADR 0066).
6. **Then, in order:** public operation (403), scope (403), IP allow-list — CIDR blocks, empty =
   anywhere — (403 `api_key_ip_denied`), per-key rate limit — the key's own or
   `API_KEY_REQUESTS_PER_MINUTE` (300) — (429 with `Retry-After`; the counter store being down lets
   the request through, logged, as for the Tally bridge). Each outcome is a row in the key's
   request log (`GET /api-keys/{id}/requests`), written in the same transaction as the check;
   `last_used_at`/IP are written at most once a minute per key.
7. **Lifecycle.** Expiry chosen at creation; rotation creates a new key (same member, scopes,
   allow-list, limit) and keeps the old one working for `overlap_hours` (0–168, never past its own
   expiry); revoke is immediate and final. List state: active, rotating, expired, revoked. Only
   `integrations:manage` (owners, admins, custom roles holding it) manages keys.
8. **Retention.** The request log is purged after `API_KEY_LOG_RETENTION_DAYS` (90) by
   `purge_api_key_requests` (maintenance job).

## Consequences

- An integration breaks when the member it acts for leaves: by design (offboarding revokes
  access). A "service member" can be invited for integrations that must outlive a person.
- The public subset grows by adding operation ids to `PUBLIC_OPERATIONS` (a test checks every
  one exists, is flagged, and that writes need write scopes).
- The request log is one insert per key request; volume is bounded by the rate limit and the
  retention. If it grows, monthly partitioning (ADR 0006) is the next step.
- **Legal entities (#617).** A key carries its member's legal-entity limits (ADR 0130 §3) through
  the same rule as a session (`member_entities` in `auth_service.py`), read live from
  `membership_entities` at every request, so narrowing a member narrows their keys at once.
  `X-Entity-Id` is honoured as for a session (403 `entity_forbidden` outside the member's
  entities), raised after the key's own checks, its request-log row recording the outcome
  `entity_forbidden` (migration 0610); a manager limited to some entities can't create, update
  or rotate a key for a member who works in more entities (403 `entity_wider_than_you`).
